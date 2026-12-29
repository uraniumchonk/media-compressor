"""Pipeline: parallel video/image compression orchestration."""
from __future__ import annotations

import shutil
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .backup import backup_file
from .cancel import CancelledError
from .ffmpeg_util import find_ffmpeg, probe, resolve_video_container
from .image_worker import compress_image
from .models import FileItem, QUALITY_PRESETS, Settings
from .replace import replace_inplace
from .video_worker import compress_video

_BACKUP_DIR = "__backup__"

# Default CRF for CPU encoders not covered by QUALITY_PRESETS.
_DEFAULT_CRF = {"libx264": 23, "libx265": 24, "libsvtav1": 30}


def _tmp_path(src: Path, ext: str) -> Path:
    """Unique temp path next to ``src``. The stem still ends with ``_tmp``
    (so the scanner keeps excluding orphans), and the unique suffix makes
    a collision with another temp file or an existing user file impossible.
    """
    while True:
        cand = src.parent / f"{src.stem}_{uuid.uuid4().hex[:8]}_tmp{ext}"
        if not cand.exists():
            return cand


def _drop_tmp(tmp: Path) -> None:
    """Remove a failed or cancelled item's temp file. Best effort: an error
    here must never replace the error that stopped the item. The name is
    unique to this item (``_tmp_path``), so no other file can be hit; after a
    successful replace the temp path no longer exists."""
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass


def _fmt_size(nbytes: int) -> str:
    """Format bytes as human-readable string."""
    if nbytes < 1024:
        return f"{nbytes} B"
    elif nbytes < 1024 ** 2:
        return f"{nbytes / 1024:.1f} KB"
    elif nbytes < 1024 ** 3:
        return f"{nbytes / 1024 ** 2:.1f} MB"
    else:
        return f"{nbytes / 1024 ** 3:.2f} GB"


def run_pipeline(items: list[FileItem], settings: Settings,
                 progress_cb: Callable, log_cb: Callable,
                 current_cb: Callable | None = None,
                 cancel_event: threading.Event | None = None) -> dict:
    """Compress all items in parallel; return success/failure summary + stats.

    - current_cb(name): called when a file starts processing (for GUI status).
    - cancel_event: when set, the in-flight ffmpeg process is killed
      immediately (forceful cancel) and all remaining files are marked
      "cancelled" without waiting.
    - Items whose kind is not "video"/"image" (e.g. desktop.ini) are never
      processed and are excluded from the progress total, so the progress
      bar can no longer stall at N-1/N.
    """
    video_items = [i for i in items if i.kind == "video"]
    image_items = [i for i in items if i.kind == "image"]
    for i in items:
        if i.kind not in ("video", "image"):
            i.status = "skipped"
            log_cb(f"SKIP: {i.path.name} (non-media file)")
    total = len(video_items) + len(image_items)

    lock = threading.Lock()
    state = {"done": 0, "saved_bytes": 0}
    # Track per-format stats: key=(ext, action), value=count
    stats_counter: Counter = Counter()
    # Track saved bytes per extension: ext -> saved bytes
    saved_by_ext: Counter = Counter()

    def _cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    def _tick() -> None:
        with lock:
            state["done"] += 1
            progress_cb(state["done"], total)

    def _record_stat(item: FileItem, action: str) -> None:
        ext = item.path.suffix.lstrip(".").upper()
        with lock:
            stats_counter[(ext, action)] += 1

    def _finish(item: FileItem, tmp_path: Path, orig_size: int,
                new_size: int, new_ext: str | None, *, overwrite: bool = True) -> None:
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
                new_name = str(Path(new_name).with_suffix(new_ext))
        with lock:
            new_path = replace_inplace(tmp_path, item.path, new_ext, new_name,
                                       overwrite=overwrite)

        # Record savings (keyed by the source extension)
        saved = orig_size - new_size
        ext = item.path.suffix.lstrip(".").upper()
        with lock:
            state["saved_bytes"] += saved
            if saved > 0:
                saved_by_ext[ext] += saved

        # Determine action description
        if new_ext is None:
            action = "壓縮"
        else:
            action = f"壓縮並轉換為 {new_ext.lstrip('.').upper()}"
        _record_stat(item, action)

        # Point the item at the file that now exists on disk (the name
        # may have changed, e.g. photo.png -> photo.jpg).
        item.path = new_path
        item.size = new_size
        item.status = "done"
        log_cb(f"OK: {item.path.name} (saved {_fmt_size(saved)})")
        _tick()

    def _process_video(item: FileItem) -> None:
        if _cancelled():
            item.status = "cancelled"
            _tick()
            return
        item.status = "processing"
        if current_cb:
            current_cb(item.path.name)
        ffmpeg_path = find_ffmpeg()
        if ffmpeg_path is None:
            raise RuntimeError("ffmpeg not found")
        probe_info = probe(item.path)
        audio_codec = probe_info.get("audio_codec")
        deinterlace = probe_info.get("interlaced", False)
        subtitles = probe_info.get("subtitle_codecs", ())
        orig_bitrate = probe_info.get("video_bitrate")  # bits/s or None
        orig_size = item.path.stat().st_size

        codec_key = settings.video_codec.replace("_nvenc", "")
        crf = QUALITY_PRESETS[settings.quality].get(
            codec_key, _DEFAULT_CRF.get(settings.video_codec, 23))
        if settings.custom_crf_enabled:
            crf = settings.custom_crf

        requested_container = (item.path.suffix.lower().lstrip(".")
                               if settings.container == "keep" else settings.container)
        target = resolve_video_container(item.path, settings.container, settings.video_codec, subtitles)
        changed_container = target != requested_container
        container = target if changed_container else settings.container
        if changed_container:
            log_cb(f"{item.path.name}: using {target.upper()} for video or subtitle compatibility")
        new_ext = None if container == "keep" else "." + container
        # _tmp_path is uuid-unique and keeps the original extension's
        # spelling, so clip.MP4 and clip.mp4 cannot share a temp output on
        # a case-sensitive filesystem.
        tmp_path = _tmp_path(item.path, new_ext or item.path.suffix)

        # Determine mode + target bitrate
        mode = settings.mode
        target_bitrate_k = None
        if mode == "bitrate":
            target_bitrate_k = round(settings.target_bitrate * 1000)  # Mbps -> kbps
        elif mode == "percent":
            if orig_bitrate is None:
                mode = "crf"
            else:
                mode = "bitrate"
                target_bitrate_k = int(orig_bitrate / 1000 * settings.target_percent / 100)
                if target_bitrate_k < 100:
                    target_bitrate_k = 100

        if deinterlace:
            log_cb(f"Deinterlacing: {item.path.name}")
        try:
            compress_video(item.path, tmp_path, ffmpeg_path, settings.video_codec,
                           container, crf, audio_codec,
                           mode=mode, target_bitrate_k=target_bitrate_k,
                           preset=settings.encoder_preset,
                           audio_bitrate=settings.audio_bitrate,
                           max_height=settings.max_height, deinterlace=deinterlace,
                           subtitles=subtitles, cancel_event=cancel_event)

            # skip_larger check
            new_size = tmp_path.stat().st_size
            if settings.skip_larger and new_size >= orig_size:
                tmp_path.unlink(missing_ok=True)
                item.status = "skipped"
                log_cb(f"SKIP: {item.path.name} (not smaller)")
                _tick()
                return

            _finish(item, tmp_path, orig_size, new_size, new_ext,
                    overwrite=not changed_container)
        except Exception:
            # CancelledError is a RuntimeError, so one clause covers a
            # cancelled or failed item: its unique temp file never survives.
            _drop_tmp(tmp_path)
            raise

    def _process_image(item: FileItem) -> None:
        if _cancelled():
            item.status = "cancelled"
            _tick()
            return
        item.status = "processing"
        if current_cb:
            current_cb(item.path.name)
        orig_size = item.path.stat().st_size
        out_format = "keep" if settings.image_out == "keep" else settings.image_out
        if settings.image_out == "keep":
            new_ext = None
        elif settings.image_out == "png":
            new_ext = ".png"
        elif settings.image_out == "jpg":
            new_ext = ".jpg"
        else:
            new_ext = None

        tmp_path = _tmp_path(item.path, new_ext or item.path.suffix)

        try:
            compress_image(item.path, tmp_path, out_format,
                           settings.image_quality,
                           remove_metadata=settings.remove_metadata,
                           png_lossy=settings.png_lossy)

            # skip_larger check
            new_size = tmp_path.stat().st_size
            if settings.skip_larger and new_size >= orig_size:
                tmp_path.unlink(missing_ok=True)
                item.status = "skipped"
                log_cb(f"SKIP: {item.path.name} (not smaller)")
                _tick()
                return

            _finish(item, tmp_path, orig_size, new_size, new_ext)
        except Exception:
            _drop_tmp(tmp_path)
            raise

    def _safe(fn, item: FileItem) -> None:
        try:
            fn(item)
        except CancelledError:
            # Forceful cancel: ffmpeg was killed mid-file. The original file
            # is untouched; count it as cancelled, not failed.
            item.status = "cancelled"
            log_cb(f"CANCELLED: {item.path.name} (interrupted)")
            _tick()
        except Exception as e:
            item.status = "failed"
            log_cb(f"FAIL: {item.path.name} — {e}")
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
    failed_items = [i for i in media_items if i.status == "failed"]
    skipped_items = [i for i in media_items if i.status == "skipped"]
    cancelled_items = [i for i in media_items if i.status == "cancelled"]

    # Build stats list: [(ext, action, count), ...] sorted by count desc
    stats = [
        {"ext": ext, "action": action, "count": count}
        for (ext, action), count in sorted(
            stats_counter.items(), key=lambda x: -x[1])
    ]

    # Per-format savings, sorted by bytes saved (desc).
    saved_by_ext_list = [
        {"ext": ext, "saved": n}
        for ext, n in sorted(saved_by_ext.items(), key=lambda x: -x[1])
    ]

    return {
        "success": total - len(failed_items) - len(skipped_items)
                    - len(cancelled_items),
        "failed": len(failed_items),
        "skipped": len(skipped_items),
        "cancelled": len(cancelled_items),
        "failed_files": [str(i.path) for i in failed_items],
        "stats": stats,
        "saved_bytes": state["saved_bytes"],
        "saved_by_ext": saved_by_ext_list,
        "elapsed": elapsed,
    }


def verify_files(items: list[FileItem]) -> dict:
    """Verify that every item's final file exists on disk.

    Called after the pipeline finishes: the start count is the number of
    items, the end count is how many of their final files (item.path is
    updated to the post-replacement name for done items) still exist.
    Returns {"start": N, "end": M, "missing": [path, ...]}.
    """
    start = len(items)
    missing = [str(i.path) for i in items if not i.path.exists()]
    return {"start": start, "end": start - len(missing), "missing": missing}


def delete_backups(items: list[FileItem]) -> list[Path]:
    """Delete the __backup__ directories next to the given files.

    Returns the directories that were actually deleted.
    """
    dirs = {i.path.parent / _BACKUP_DIR for i in items}
    deleted: list[Path] = []
    for d in sorted(dirs):
        if d.is_dir():
            shutil.rmtree(d)
            deleted.append(d)
    return deleted
