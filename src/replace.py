"""Atomic in-place file replacement for Media Compressor."""
from __future__ import annotations

import os
import threading
from pathlib import Path

_NEW_NAME_LOCK = threading.Lock()


def _is_same_file(a: Path, b: Path) -> bool:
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
                    new_name: str | None = None, *, overwrite: bool = True) -> Path:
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
        if _is_same_file(dest, new_path):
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
