"""safety: tmp naming, atomic replace contracts, backups (v1 parity)."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from mc.safety import (
    BACKUP_DIR,
    backup_file,
    delete_backups,
    drop_tmp,
    is_same_file,
    replace_inplace,
    tmp_path as make_tmp,   # renamed: pytest injects its own tmp_path fixture
)


def _write(path: Path, data: bytes = b"original") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# -- tmp_path / drop_tmp ------------------------------------------------------

def test_tmp_path_unique_and_marked(tmp_path):
    src = _write(tmp_path / "clip.mp4")
    a = make_tmp(src, ".mp4")
    b = make_tmp(src, ".mp4")
    assert a != b                              # uuid-unique
    assert a.stem.endswith("_tmp")             # scanner-excludable
    assert a.suffix == ".mp4"
    assert a.parent == src.parent
    assert not a.exists()                      # never creates the file


def test_drop_tmp_removes_and_tolerates_missing(tmp_path):
    p = _write(tmp_path / "x_tmp.mp4")
    drop_tmp(p)
    assert not p.exists()
    drop_tmp(tmp_path / "gone_tmp.mp4")        # missing is fine


# -- is_same_file --------------------------------------------------------------

def test_is_same_file_literal_and_symlink(tmp_path):
    real = _write(tmp_path / "a.bin")
    link = tmp_path / "b.bin"
    link.symlink_to(real)
    assert is_same_file(real, real)
    assert is_same_file(real, link)
    other = _write(tmp_path / "c.bin", b"different")
    assert not is_same_file(real, other)


def test_is_same_file_missing_is_false(tmp_path):
    assert not is_same_file(tmp_path / "nope", tmp_path / "nada")


# -- replace_inplace -----------------------------------------------------------

def test_replace_plain(tmp_path):
    dest = _write(tmp_path / "a.bin", b"old")
    tmp = _write(tmp_path / "a_tmp.bin", b"new")
    out = replace_inplace(tmp, dest)
    assert out == dest
    assert dest.read_bytes() == b"new"
    assert not tmp.exists()


def test_replace_new_ext_moves_and_removes_original(tmp_path):
    dest = _write(tmp_path / "photo.png", b"old")
    tmp = _write(tmp_path / "photo_tmp.jpg", b"new")
    out = replace_inplace(tmp, dest, new_ext=".jpg")
    assert out == tmp_path / "photo.jpg"
    assert out.read_bytes() == b"new"
    assert not dest.exists()
    assert not tmp.exists()


def test_replace_new_name_template(tmp_path):
    dest = _write(tmp_path / "photo.png", b"old")
    tmp = _write(tmp_path / "photo_tmp.jpg", b"new")
    out = replace_inplace(tmp, dest, new_name="renamed.jpg")
    assert out == tmp_path / "renamed.jpg"
    assert out.read_bytes() == b"new"
    assert not dest.exists()


def test_replace_new_name_escape_refused(tmp_path):
    dest = _write(tmp_path / "sub" / "photo.png", b"old")
    tmp = _write(tmp_path / "sub" / "photo_tmp.jpg", b"new")
    with pytest.raises(ValueError, match="escapes"):
        replace_inplace(tmp, dest, new_name="../evil.jpg")
    assert not tmp.exists()                    # temp cleaned up
    assert dest.read_bytes() == b"old"         # original preserved


def test_replace_never_overwrites_existing_target(tmp_path):
    dest = _write(tmp_path / "photo.png", b"old")
    tmp = _write(tmp_path / "photo_tmp.jpg", b"new")
    existing = _write(tmp_path / "photo.jpg", b"someone else's file")
    with pytest.raises(FileExistsError, match="Output already exists"):
        replace_inplace(tmp, dest, new_ext=".jpg")
    assert existing.read_bytes() == b"someone else's file"   # untouched
    assert dest.exists() and dest.read_bytes() == b"old"     # original intact
    assert not tmp.exists()                    # temp cleaned up


def test_overwrite_flag_cannot_relax(tmp_path):
    dest = _write(tmp_path / "photo.png", b"old")
    tmp = _write(tmp_path / "photo_tmp.jpg", b"new")
    _write(tmp_path / "photo.jpg", b"other")
    with pytest.raises(FileExistsError):
        replace_inplace(tmp, dest, new_ext=".jpg", overwrite=True)


def test_replace_same_file_extension_is_inplace(tmp_path):
    # .mp4 -> .mp4: new_path == dest -> same-file branch, never unlink.
    dest = _write(tmp_path / "clip.mp4", b"old")
    tmp = _write(tmp_path / "clip_tmp.mp4", b"new")
    out = replace_inplace(tmp, dest, new_ext=".mp4")
    assert out == dest
    assert dest.read_bytes() == b"new"


def test_replace_case_only_rename_swaps_safely(tmp_path):
    # Windows case-only situation, simulated with a symlink that resolves
    # to dest: the same-file branch must rename-first then swap, and the
    # original's content must survive the whole sequence.
    dest = _write(tmp_path / "clip.MP4", b"old")
    alias = tmp_path / "clip.mp4"
    alias.symlink_to(dest)
    tmp = _write(tmp_path / "clip_tmp.mp4", b"new")
    out = replace_inplace(tmp, dest, new_ext=".mp4")
    assert out == tmp_path / "clip.mp4"
    assert out.read_bytes() == b"new"          # result in place
    assert not tmp.exists()


# -- backup / delete_backups ---------------------------------------------------

def test_backup_file_copies_with_metadata(tmp_path):
    src = _write(tmp_path / "clip.mp4", b"data")
    old = time.time() - 100
    os.utime(src, (old, old))
    dest = backup_file(src)
    assert dest == tmp_path / BACKUP_DIR / "clip.mp4"
    assert dest.read_bytes() == b"data"
    assert abs(dest.stat().st_mtime - old) < 2   # copy2 preserves mtime


def test_delete_backups_removes_given_dirs_only(tmp_path):
    a = _write(tmp_path / "dir1" / "x.mp4")
    b = _write(tmp_path / "dir2" / "y.mp4")
    backup_file(a)
    backup_file(b)
    stray = tmp_path / "dir3" / BACKUP_DIR
    stray.mkdir(parents=True)                  # no source file -> untouched
    deleted = delete_backups([a, b])
    assert not (tmp_path / "dir1" / BACKUP_DIR).exists()
    assert not (tmp_path / "dir2" / BACKUP_DIR).exists()
    assert stray.is_dir()
    assert deleted == [tmp_path / "dir1" / BACKUP_DIR,
                       tmp_path / "dir2" / BACKUP_DIR]
    # Deleting again is a no-op (dir already gone).
    assert delete_backups([a]) == []
