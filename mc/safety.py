"""Filesystem safety: unique temp names, atomic replace, backups.

This module carries the v1 data-loss fix contracts verbatim:

- temp files are uuid-unique and their stem ends with ``_tmp`` (the
  scanner excludes those, so orphans from interrupted runs are never
  re-processed);
- a different file already at the target name is NEVER overwritten
  (``FileExistsError``) — the ``overwrite`` flag can only tighten this,
  never relax it;
- a template output name may not escape the target folder
  (``ValueError``);
- when the new name is the SAME file as the destination (including a
  case-only difference on Windows), the original is renamed first and
  the temp swapped in second — a failure can never destroy the original;
- every failure path cleans up the temp file and preserves the original.
"""
from __future__ import annotations

import os
import shutil
import threading
import uuid
from pathlib import Path

BACKUP_DIR = "__backup__"
TEST_OUTPUT_DIR = "__test_output__"

_NEW_NAME_LOCK = threading.Lock()


def tmp_path(src: Path, ext: str) -> Path:
    """Unique temp path next to ``src`` (the file is NOT created).

    The stem still ends with ``_tmp`` (so the scanner keeps excluding
    orphans), and the uuid suffix makes a collision with another temp
    file or an existing user file impossible.
    """
    while True:
        cand = src.parent / f"{src.stem}_{uuid.uuid4().hex[:8]}_tmp{ext}"
        if not cand.exists():
            return cand


def drop_tmp(tmp: Path) -> None:
    """Remove a failed or cancelled item's temp file.

    Best effort: an error here must never replace the error that stopped
    the item. The name is unique to this item (:func:`tmp_path`), so no
    other file can be hit; after a successful replace the temp path no
    longer exists.
    """
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass


def is_same_file(a: Path, b: Path) -> bool:
    """True if ``a`` and ``b`` refer to the same file on this filesystem.

    Compare the resolved spelling, since case sensitivity can vary by
    directory. Use strings because WindowsPath equality folds case even
    when the directory itself is case-sensitive.
    """
    if str(a) == str(b):
        return True
    try:
        return str(a.resolve(strict=True)) == str(b.resolve(strict=True))
    except OSError:
        return False


def replace_inplace(tmp: Path, dest: Path, new_ext: str | None = None,
                    new_name: str | None = None, *,
                    overwrite: bool = True) -> Path:
    """Atomically replace ``dest`` with ``tmp``.

    - new_ext is None and new_name is None: os.replace(tmp, dest);
      returns dest.
    - new_name is not None: the file is moved to dest.parent / new_name
      (custom output name, e.g. from a filename template); new_ext is
      ignored. Returns the new path.
    - new_ext is not None (and new_name is None): os.replace(tmp,
      dest.with_suffix(new_ext)), then removes the original dest; returns
      the new path.
    - If the final name equals dest's name (exactly, or up to case on a
      case-insensitive filesystem such as Windows), the two names are the
      SAME file. Replacing tmp onto the new name and then unlinking dest
      would delete the just-compressed result. In that case the original
      is renamed to the new name first (case-only rename, content
      preserved), and only then is tmp swapped in — so a failure can
      never destroy the original data.
    - A different file already at the new name is never overwritten
      (FileExistsError), and a template name may not leave dest's folder
      (ValueError).
    - On failure: cleans up tmp (if present) and re-raises; the original
      file's content is always preserved (possibly under the new name).
    - The overwrite flag can only tighten: a different file already at
      the new name is always refused (FileExistsError), overwrite=True
      or not.
    """
    try:
        if new_name is not None:
            new_path = dest.parent / new_name
            if os.path.realpath(new_path.parent) != os.path.realpath(dest.parent):
                raise ValueError(
                    f"output name escapes the target folder: {new_name!r}")
        elif new_ext is not None:
            new_path = dest.with_suffix(new_ext)
        else:
            os.replace(tmp, dest)
            return dest
        if is_same_file(dest, new_path):
            # Same file on this filesystem (e.g. .mp4 -> .mp4 anywhere,
            # or .MP4 -> .mp4 on Windows). Never unlink here.
            if str(dest) != str(new_path):
                os.replace(dest, new_path)  # case-only rename
            os.replace(tmp, new_path)
            return new_path
        # The pipeline's worker threads may aim two sources (a.png, a.webp)
        # at one name (a.jpg): check and move under one lock. A different
        # file already at the target name is never overwritten; the
        # overwrite flag can only tighten this, never relax it.
        with _NEW_NAME_LOCK:
            if os.path.lexists(new_path):
                raise FileExistsError(f"Output already exists: {new_path}")
            os.replace(tmp, new_path)
        dest.unlink()
        return new_path
    except (OSError, ValueError):
        if tmp.exists():
            tmp.unlink()
        raise


def backup_file(src: Path) -> Path:
    """Back up ``src`` into a ``__backup__`` folder next to it.

    The destination is ``src.parent / __backup__ / <src.name>``. Parent
    directories are created as needed and the copy preserves metadata via
    ``shutil.copy2``. Returns the backup destination path.

    Using the file's own parent (not an external root) makes this work
    even when files span multiple drives / folders.
    """
    backup_dest = src.parent / BACKUP_DIR / src.name
    backup_dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, backup_dest)
    return backup_dest


def delete_backups(paths: list[Path]) -> list[Path]:
    """Delete the ``__backup__`` directories next to the given files.

    ``paths`` are the ORIGINAL source locations (where the backups were
    written), not post-replace names. Returns the directories that were
    actually deleted.

    A planted SYMLINK named ``__backup__`` is unlinked, never followed —
    ``shutil.rmtree`` refuses symlinks (OSError) and following one could
    delete a folder outside the tree.
    """
    dirs = {p.parent / BACKUP_DIR for p in paths}
    deleted: list[Path] = []
    for d in sorted(dirs):
        if d.is_symlink():
            d.unlink(missing_ok=True)
            deleted.append(d)
        elif d.is_dir():
            shutil.rmtree(d)
            deleted.append(d)
    return deleted
