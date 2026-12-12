"""Folder scanning, classification and load-time filtering.

Parity with v1's scanner plus:
- ``scan()`` accepts a single file as well as a folder (CLI convenience);
- load-time filters (include_video / include_image / ext_filter) live here
  instead of inside the GUI (v1 applied them in ``_on_files_loaded``).
"""
from __future__ import annotations

import os
from pathlib import Path

from .models import (
    IMAGE_EXTS,
    VIDEO_EXTS,
    MediaItem,
    MediaKind,
    Settings,
)

BACKUP_DIR = "__backup__"
TEST_OUTPUT_DIR = "__test_output__"
SKIP_DIRS = frozenset({BACKUP_DIR, TEST_OUTPUT_DIR})

# Temp files written by the pipeline during compression (uuid stem + "_tmp").
# Orphans from interrupted runs must never be picked up as sources — they
# collide with the live temp file of the same name.
TMP_MARKER = "_tmp"


def is_tmp_name(name: str) -> bool:
    """True if the filename is one of our temp files (stem ends with _tmp)."""
    return Path(name).stem.endswith(TMP_MARKER)


def classify(suffix: str) -> MediaKind:
    """Classify a file extension as video / image / unknown (case-insensitive)."""
    low = suffix.lower()
    if low in VIDEO_EXTS:
        return MediaKind.VIDEO
    if low in IMAGE_EXTS:
        return MediaKind.IMAGE
    return MediaKind.UNKNOWN


def make_item(path: Path) -> MediaItem:
    """Build a MediaItem for one existing file (path resolved, size read)."""
    resolved = Path(path).resolve()
    return MediaItem(path=resolved, kind=classify(resolved.suffix),
                     size=resolved.stat().st_size)


def scan(root: Path, recursive: bool = True) -> list[MediaItem]:
    """Scan ``root`` for media files and return classified MediaItems.

    - ``root`` may be a folder or a single file (a directly dropped/passed
      file is always included, even of unknown kind — the pipeline decides
      what to skip).
    - recursive=True walks all subdirectories; False only the top level.
    - Directories named ``__backup__`` / ``__test_output__`` are skipped.
    - Hidden files (name starting with ".") are excluded.
    - Temp files (stem ending with ``_tmp``) are excluded — orphans from
      interrupted runs must never be re-processed.
    - Results are sorted by absolute path for determinism.
    - Raises FileNotFoundError when ``root`` does not exist.
    """
    root = Path(root)
    if not root.exists():
        raise FileNotFoundError(f"scan root does not exist: {root}")

    items: list[MediaItem] = []
    if root.is_file():
        items.append(make_item(root))
    elif not recursive:
        for entry in root.iterdir():
            if entry.is_dir() or entry.name.startswith(".") or is_tmp_name(entry.name):
                continue
            items.append(make_item(entry))
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            # Prune backup/test dirs in-place so os.walk won't descend.
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if name.startswith(".") or is_tmp_name(name):
                    continue
                items.append(make_item(Path(dirpath) / name))

    items.sort(key=lambda item: item.path)
    return items


def filter_items(items: list[MediaItem], settings: Settings) -> list[MediaItem]:
    """Apply the load-time filters: include_video / include_image / ext_filter.

    The include flags only gate video/image items (unknown-kind items are
    never gated by them — the pipeline marks those skipped); ``ext_filter``
    applies to every item regardless of kind (v1 parity).
    """
    allow = settings.ext_allowlist
    out: list[MediaItem] = []
    for item in items:
        if item.kind is MediaKind.VIDEO and not settings.include_video:
            continue
        if item.kind is MediaKind.IMAGE and not settings.include_image:
            continue
        if allow is not None and item.path.suffix.lower() not in allow:
            continue
        out.append(item)
    return out
