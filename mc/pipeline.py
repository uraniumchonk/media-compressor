"""Pipeline: parallel video/image compression orchestration.

v1 parity plus:
- typed :class:`RunResult` / :class:`VerifyResult` instead of loose dicts;
- ``MediaItem.path`` is never mutated (v1 mutated it to the post-replace
  name); results land in ``out_path`` and ``final_path`` resolves;
- the image webp latent bug is fixed: v1 mapped any non-keep/png/jpg
  ``image_out`` to ``new_ext=None`` (in-place replace with mismatched
  content); v2 derives the extension symmetrically (``webp`` -> ``.webp``);
- callbacks are optional (CLI and headless tests do not need a GUI).
"""
from __future__ import annotations

import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .errors import CancelledError, ToolNotFound
from .ffmpeg_runner import run_ffmpeg
from .images import compress_image
from .models import (
    ImageOutput,
    ItemStatus,
    MediaItem,
    MediaKind,
    RunResult,
    Settings,
)
from .plans import make_video_plan
from .probe import find_ffmpeg, probe
from .safety import (
    backup_file,
    delete_backups as _delete_backup_dirs,
    drop_tmp,
    replace_inplace,
    tmp_path,
)
from .util import fmt_size

ProgressCb = Callable[[int, int], None]
LogCb = Callable[[str], None]
CurrentCb = Callable[[str], None]


@dataclass
class VerifyResult:
    """Post-run existence check over the items' final files."""

    start: int
    end: int
    missing: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing


def run_pipeline(items: list[MediaItem], settings: Settings,
                 progress_cb: ProgressCb | None = None,
                 log_cb: LogCb | None = None,
                 current_cb: CurrentCb | None = None,
                 cancel_event: threading.Event | None = None) -> RunResult:
    """Compress all items in parallel; return a typed summary.

    - ``current_cb(name)``: called when a file starts processing (GUI status).
    - ``cancel_event``: when set, the in-flight ffmpeg process is killed
      immediately (forceful cancel) and all remaining files are marked
      "cancelled" without waiting.
    - Items whose kind is not video/image (e.g. desktop.ini) are never
      processed and are excluded from the progress total, so the progress
      bar cannot stall at N-1/N.
    """
    log = log_cb or (lambda _msg: None)
    tick_progress = progress_cb or (lambda _done, _total: None)

    video_items = [i for i in items if i.kind is MediaKind.VIDEO]
    image_items = [i for i in items if i.kind is MediaKind.IMAGE]
    for i in items:
        if i.kind not in (MediaKind.VIDEO, MediaKind.IMAGE):
            i.status = ItemStatus.SKIPPED
            log(f"SKIP: {i.path.name} (non-media file)")
    total = len(video_items) + len(image_items)

    lock = threading.Lock()
    state = {"done": 0, "saved_bytes": 0}
    # Per-(extension, action) counts and per-extension saved bytes.
    stats_counter: Counter = Counter()
    saved_by_ext: Counter = Counter()

    def _cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    def _tick() -> None:
        with lock:
            state["done"] += 1
            tick_progress(state["done"], total)

    def _record_stat(item: MediaItem, action: str) -> None:
        ext = item.path.suffix.lstrip(".").upper()
        with lock:
            stats_counter[(ext, action)] += 1

    def _finish(item: MediaItem, tmp: Path, orig_size: int,
                new_size: int, new_ext: str | None, *,
                overwrite: bool = True) -> None:
        """Shared post-compress: backup, replace, stats, log."""
        if settings.backup:
            backup_file(item.path)
        # Custom output name from the template ({stem} / {ext} placeholders);
        # empty template keeps the default naming (stem + new extension).
        new_name = None
        if settings.output_template:
            out_ext = (new_ext or item.path.suffix).lstrip(".")
            new_name = settings.output_template.format(
                stem=item.path.stem, ext=out_ext)
            if not overwrite and new_ext:
                # Forced container change: the template must not leave the
                # file without the extension the muxer actually wrote.
                new_name = str(Path(new_name).with_suffix(new_ext))
        with lock:
            new_path = replace_inplace(tmp, item.path, new_ext, new_name,
                                       overwrite=overwrite)

        # Record savings (keyed by the SOURCE extension).
        saved = orig_size - new_size
        ext = item.path.suffix.lstrip(".").upper()
        with lock:
            state["saved_bytes"] += saved
            if saved > 0:
                saved_by_ext[ext] += saved

        if new_ext is None:
            action = "壓縮"
        else:
            action = f"壓縮並轉換為 {new_ext.lstrip('.').upper()}"
        _record_stat(item, action)

        # Point the item at the file that now exists on disk (the name may
        # have changed, e.g. photo.png -> photo.jpg). ``path`` stays the
        # source; ``out_path`` is the result.
        item.out_path = new_path
        item.size = new_size
        item.status = ItemStatus.DONE
        log(f"OK: {item.path.name} (saved {fmt_size(saved)})")
        _tick()

    def _check_skip_larger(item: MediaItem, tmp: Path,
                           orig_size: int) -> int | None:
        """skip_larger gate: returns new_size, or None when skipped."""
        new_size = tmp.stat().st_size
        if settings.skip_larger and new_size >= orig_size:
            drop_tmp(tmp)
            item.status = ItemStatus.SKIPPED
            log(f"SKIP: {item.path.name} (not smaller)")
            _tick()
            return None
        return new_size

    def _process_video(item: MediaItem) -> None:
        if _cancelled():
            item.status = ItemStatus.CANCELLED
            _tick()
            return
        item.status = ItemStatus.PROCESSING
        if current_cb:
            current_cb(item.path.name)
        ffmpeg_path = find_ffmpeg()
        if ffmpeg_path is None:
            raise ToolNotFound("ffmpeg not found")
        info = probe(item.path)
        orig_size = item.path.stat().st_size

        plan = make_video_plan(item.path, info, settings)
        if plan.deinterlaced:
            log(f"Deinterlacing: {item.path.name}")
        if plan.container_changed:
            log(f"{item.path.name}: using {str(plan.container).upper()} "
                "for video or subtitle compatibility")

        # tmp keeps the resolved extension's spelling and a uuid stem, so
        # clip.MP4 and clip.mp4 cannot share a temp on a case-sensitive
        # filesystem (v1 FIXES contract).
        tmp = tmp_path(item.path, plan.new_ext or item.path.suffix)
        try:
            argv = plan.command(item.path, tmp, settings)
            argv[0] = ffmpeg_path
            run_ffmpeg(argv, cancel_event=cancel_event)

            new_size = _check_skip_larger(item, tmp, orig_size)
            if new_size is None:
                return
            _finish(item, tmp, orig_size, new_size, plan.new_ext,
                    overwrite=not plan.container_changed)
        except Exception:
            # CancelledError is in the McError family; one clause covers a
            # cancelled or failed item: its unique temp file never survives.
            drop_tmp(tmp)
            raise

    def _process_image(item: MediaItem) -> None:
        if _cancelled():
            item.status = ItemStatus.CANCELLED
            _tick()
            return
        item.status = ItemStatus.PROCESSING
        if current_cb:
            current_cb(item.path.name)
        orig_size = item.path.stat().st_size

        # v2 fix: extension derived symmetrically for every non-keep
        # output (v1's else-branch mapped e.g. webp to None — in-place
        # replace with mismatched content; unreachable from the v1 GUI,
        # reachable from a config file).
        new_ext = (None if settings.image_out is ImageOutput.KEEP
                   else f".{settings.image_out}")
        tmp = tmp_path(item.path, new_ext or item.path.suffix)
        try:
            compress_image(item.path, tmp, str(settings.image_out),
                           settings.image_quality,
                           remove_metadata=settings.remove_metadata,
                           png_lossy=settings.png_lossy)

            new_size = _check_skip_larger(item, tmp, orig_size)
            if new_size is None:
                return
            _finish(item, tmp, orig_size, new_size, new_ext)
        except Exception:
            drop_tmp(tmp)
            raise

    def _safe(fn, item: MediaItem) -> None:
        try:
            fn(item)
        except CancelledError:
            # Forceful cancel: ffmpeg was killed mid-file. The original
            # file is untouched; count it as cancelled, not failed.
            item.status = ItemStatus.CANCELLED
            item.error = "cancelled"
            log(f"CANCELLED: {item.path.name} (interrupted)")
            _tick()
        except Exception as e:
            item.status = ItemStatus.FAILED
            item.error = str(e)
            log(f"FAIL: {item.path.name} — {e}")
            _tick()

    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=settings.video_workers) as vp, \
            ThreadPoolExecutor(max_workers=settings.image_workers) as ip:
        vfutures = [vp.submit(_safe, _process_video, i) for i in video_items]
        ifutures = [ip.submit(_safe, _process_image, i) for i in image_items]
        for f in vfutures + ifutures:
            f.result()
    elapsed = time.monotonic() - start

    # Summary counts cover media files only (the progress total); non-media
    # files are reported in the log, not in the numbers.
    media_items = video_items + image_items
    failed_items = [i for i in media_items if i.status is ItemStatus.FAILED]
    skipped_items = [i for i in media_items if i.status is ItemStatus.SKIPPED]
    cancelled_items = [i for i in media_items
                       if i.status is ItemStatus.CANCELLED]

    stats = [
        {"ext": ext, "action": action, "count": count}
        for (ext, action), count in sorted(
            stats_counter.items(), key=lambda x: -x[1])
    ]
    saved_by_ext_list = [
        {"ext": ext, "saved": n}
        for ext, n in sorted(saved_by_ext.items(), key=lambda x: -x[1])
    ]

    return RunResult(
        total=total,
        success=total - len(failed_items) - len(skipped_items)
                - len(cancelled_items),
        failed=len(failed_items),
        skipped=len(skipped_items),
        cancelled=len(cancelled_items),
        failed_files=[str(i.path) for i in failed_items],
        stats=stats,
        saved_bytes=state["saved_bytes"],
        saved_by_ext=saved_by_ext_list,
        elapsed=elapsed,
    )


def verify_files(items: list[MediaItem]) -> VerifyResult:
    """Verify that every item's final file exists on disk.

    Called after the pipeline finishes: ``start`` is the number of items,
    ``end`` how many of their final files still exist (``final_path`` is
    the post-replace name for done items, the source otherwise).
    """
    missing = [str(i.final_path) for i in items if not i.final_path.exists()]
    return VerifyResult(start=len(items), end=len(items) - len(missing),
                        missing=missing)


def delete_backups(items: list[MediaItem]) -> list[Path]:
    """Delete the ``__backup__`` directories next to the source files.

    Backups are written next to the ORIGINAL location (where
    :func:`backup_file` ran), so the source paths — not the post-replace
    names — are the right keys. Returns the deleted directories.
    """
    return _delete_backup_dirs([i.path for i in items])
