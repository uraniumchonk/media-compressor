"""Command-line interface: scan / plan / compress / test-levels / config.

v1 was GUI-only; the CLI makes the same engine scriptable — and gives
``--dry-run`` somewhere to live (the decision layer is pure, so plans
can be printed without touching a single file).

Exit codes: 0 = success (or nothing to do), 1 = per-file failures,
2 = usage / environment / config error.
"""
from __future__ import annotations

import argparse
import json
import shlex
import sys
from dataclasses import replace
from pathlib import Path

from .errors import McError
from .models import ImageOutput, MediaItem, MediaKind, Settings
from .pipeline import run_pipeline, verify_files
from .plans import make_video_plan
from .probe import find_ffmpeg, probe
from .safety import tmp_path
from .scanner import classify, filter_items, scan
from .testlevels import make_test_output_dir, run_levels
from .util import fmt_size


# -- helpers -------------------------------------------------------------------

def _load_settings(args: argparse.Namespace) -> Settings:
    """Settings from --config JSON, or defaults."""
    config = getattr(args, "config", None)
    if config:
        data = json.loads(Path(config).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise McError(f"config must be a JSON object: {config}")
        return Settings.from_dict(data)
    return Settings()


def _collect(paths: list[str], recursive: bool) -> list[MediaItem]:
    """Scan every path (file or folder), deduplicated by resolved path."""
    items: list[MediaItem] = []
    seen: set[Path] = set()
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            raise McError(f"path does not exist: {raw}")
        for item in scan(path, recursive=recursive):
            if item.path not in seen:
                seen.add(item.path)
                items.append(item)
    return items


def _print_summary(items: list[MediaItem], result, verify) -> None:
    print(f"成功: {result.success}  跳過: {result.skipped}  "
          f"取消: {result.cancelled}  失敗: {result.failed}  "
          f"(耗時 {result.elapsed:.1f} 秒)")
    if result.saved_bytes > 0:
        print(f"節省空間: {fmt_size(result.saved_bytes)}")
    if result.saved_by_ext:
        print("各格式節省:")
        for entry in result.saved_by_ext:
            print(f"  {entry['ext']:<6} {fmt_size(entry['saved'])}")
    print(f"檔案驗證: {verify.end}/{verify.start}"
          + ("" if verify.ok else f" 失敗 (缺 {len(verify.missing)} 個)"))
    if result.stats:
        print("-" * 30)
        for stat in result.stats:
            print(f"{stat['count']:>5} {stat['ext']}s  {stat['action']}")
    if result.failed_files:
        print(f"失敗檔案 ({result.failed}):")
        for name in result.failed_files[:20]:
            print(f"  {name}")
        if result.failed > 20:
            print(f"  ... 及另外 {result.failed - 20} 個")


def _dry_run_item(item: MediaItem, settings: Settings) -> None:
    """Print the resolved plan for one item without executing anything."""
    if item.kind is MediaKind.VIDEO:
        info = probe(item.path)
        plan = make_video_plan(item.path, info, settings)
        tmp = tmp_path(item.path, plan.new_ext or item.path.suffix)
        argv = plan.command(item.path, tmp, settings)
        print(f"# {item.path}")
        print(f"#   container: {plan.container}"
              f"{' (forced change)' if plan.container_changed else ''}"
              f"  new_ext: {plan.new_ext}")
        print(f"#   rate: {plan.rate_mode}  crf: {plan.crf}"
              f"  target: {plan.target_bitrate_k} kbps")
        print(f"#   deinterlace: {plan.deinterlaced}"
              f"  subtitles: {list(plan.subtitle_codecs)}")
        print(shlex.join(argv))
    else:
        new_ext = (None if settings.image_out is ImageOutput.KEEP
                   else f".{settings.image_out}")
        final_name = (item.path.stem + new_ext) if new_ext else item.path.name
        print(f"# {item.path}  [image]")
        print(f"#   format: {settings.image_out}  quality: "
              f"{settings.image_quality}  png_lossy: {settings.png_lossy}"
              f"  remove_metadata: {settings.remove_metadata}")
        print(f"#   result name: {final_name} (in-place replace"
              f"{'; extension ' + new_ext if new_ext else ''})")


# -- subcommands ----------------------------------------------------------------

def cmd_scan(args: argparse.Namespace) -> int:
    items = _collect([args.path], recursive=not args.no_recursive)
    for item in items:
        print(f"{str(item.kind):<7} {fmt_size(item.size):>10}  {item.path}")
    print(f"-- {len(items)} files")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    """Show the resolved ffmpeg command for one video (no execution)."""
    settings = _load_settings(args)
    path = Path(args.file)
    if classify(path.suffix) is not MediaKind.VIDEO:
        raise McError(f"not a video file: {path}")
    info = probe(path)
    plan = make_video_plan(path, info, settings)
    tmp = tmp_path(path, plan.new_ext or path.suffix)
    argv = plan.command(path, tmp, settings)
    print(f"# {path}")
    print(f"#   container: {plan.container}"
          f"{' (forced change)' if plan.container_changed else ''}"
          f"  new_ext: {plan.new_ext}")
    print(f"#   rate: {plan.rate_mode}  crf: {plan.crf}"
          f"  target: {plan.target_bitrate_k} kbps")
    print(f"#   deinterlace: {plan.deinterlaced}"
          f"  subtitles: {list(plan.subtitle_codecs)}")
    print(shlex.join(argv))
    return 0


def cmd_compress(args: argparse.Namespace) -> int:
    settings = _load_settings(args)
    if getattr(args, "backup", False):
        settings = replace(settings, backup=True)
    recursive = settings.recursive and not args.no_recursive

    items = filter_items(_collect(args.paths, recursive), settings)
    if not items:
        print("no media files to process (load-time filters?)")
        return 0

    media = [i for i in items
             if i.kind in (MediaKind.VIDEO, MediaKind.IMAGE)]
    if args.dry_run:
        errors = 0
        for item in media:
            try:
                _dry_run_item(item, settings)
            except McError as exc:
                print(f"# {item.path}\n#   ERROR: {exc}")
                errors += 1
        return 2 if errors else 0

    if any(i.kind is MediaKind.VIDEO for i in media) \
            and find_ffmpeg() is None:
        print("error: ffmpeg not found on PATH (install ffmpeg first)",
              file=sys.stderr)
        return 2

    result = run_pipeline(items, settings,
                          log_cb=lambda msg: print(msg, flush=True))
    verify = verify_files(items)
    _print_summary(items, result, verify)
    return 1 if result.failed else 0


def cmd_test_levels(args: argparse.Namespace) -> int:
    settings = _load_settings(args)
    path = Path(args.file)
    if not path.exists():
        raise McError(f"path does not exist: {args.file}")
    kind = classify(path.suffix)
    if kind is MediaKind.UNKNOWN:
        raise McError(f"not a media file: {path}")
    if kind is MediaKind.VIDEO and find_ffmpeg() is None:
        print("error: ffmpeg not found on PATH (install ffmpeg first)",
              file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else make_test_output_dir(path)
    results = run_levels(path, kind, output_dir=out,
                         codec=str(settings.video_codec),
                         log_cb=lambda msg: print(msg, flush=True))
    succeeded = sum(1 for r in results if r.ok)
    print(f"-- {succeeded}/{len(results)} levels succeeded -> {out}")
    return 0 if succeeded else 1


def cmd_config(args: argparse.Namespace) -> int:
    settings = _load_settings(args) if args.config else Settings()
    text = settings.to_json()
    print(text)
    if args.save:
        target = Path(args.save)
        target.write_text(text + "\n", encoding="utf-8")
        print(f"# saved: {target}", file=sys.stderr)
    return 0


_COMMANDS = {
    "scan": cmd_scan,
    "plan": cmd_plan,
    "compress": cmd_compress,
    "test-levels": cmd_test_levels,
    "config": cmd_config,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mc",
        description="Media Compressor v2 — batch video/image compression")
    sub = parser.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("scan", help="list media files under a path")
    sp.add_argument("path")
    sp.add_argument("--no-recursive", action="store_true")

    sp = sub.add_parser("plan",
                        help="show the resolved ffmpeg command for one "
                             "video (no execution)")
    sp.add_argument("file")
    sp.add_argument("--config", help="settings JSON")

    sp = sub.add_parser("compress", help="compress files/folders in place")
    sp.add_argument("paths", nargs="+")
    sp.add_argument("--config", help="settings JSON")
    sp.add_argument("--dry-run", action="store_true",
                    help="print resolved plans, change nothing")
    sp.add_argument("--no-recursive", action="store_true")
    sp.add_argument("--backup", action="store_true",
                    help="force backups on (overrides config)")

    sp = sub.add_parser("test-levels",
                        help="compress one file at many quality levels "
                             "into __test_output__/")
    sp.add_argument("file")
    sp.add_argument("--out", help="output directory "
                                  "(default: <file dir>/__test_output__)")
    sp.add_argument("--config", help="settings JSON")

    sp = sub.add_parser("config", help="print (or save) the settings JSON")
    sp.add_argument("--config", help="existing config to normalize")
    sp.add_argument("--save", help="write the JSON to this path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _COMMANDS[args.command](args)
    except McError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        # ValueError also covers Settings validation + JSON decode errors.
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
