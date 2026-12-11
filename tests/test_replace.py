"""Tests for src.replace: atomic in-place file replacement.

Covers the case-insensitive collision bug: when the new extension equals
the original one (exactly, or up to case on a case-insensitive filesystem
like Windows), dest and the new path are the SAME file, so the old code's
"replace onto new path, then unlink dest" deleted the compressed result.
"""
from pathlib import Path
from unittest.mock import patch

import pytest

from src.replace import _is_same_file, replace_inplace


def _make_pair(tmp_path: Path, dest_name: str) -> tuple[Path, Path]:
    dest = tmp_path / dest_name
    dest.write_text("ORIGINAL")
    tmp = tmp_path / (dest_name + ".tmp")
    tmp.write_text("COMPRESSED")
    return dest, tmp


# -- existing behaviour ----------------------------------------------------

def test_replace_same_ext(tmp_path):
    dest = tmp_path / "video.mp4"
    dest.write_text("orig")
    tmp = tmp_path / "video.mp4.tmp"
    tmp.write_text("compressed")

    result = replace_inplace(tmp, dest)

    assert result == dest
    assert dest.read_text() == "compressed"
    assert not tmp.exists()


def test_replace_new_ext(tmp_path):
    dest = tmp_path / "video.mp4"
    dest.write_text("orig")
    tmp = tmp_path / "video.mp4.tmp"
    tmp.write_text("new")

    result = replace_inplace(tmp, dest, new_ext=".mkv")

    assert result == dest.with_suffix(".mkv")
    assert (tmp_path / "video.mkv").read_text() == "new"
    assert not dest.exists()
    assert not tmp.exists()


def test_replace_failure(tmp_path):
    dest = tmp_path / "video.mp4"
    dest.write_text("orig")
    tmp = tmp_path / "video.mp4.tmp"  # does not exist

    with pytest.raises(OSError):
        replace_inplace(tmp, dest)

    assert dest.read_text() == "orig"


def test_cleanup_on_failure(tmp_path):
    dest = tmp_path / "video.mp4"
    dest.write_text("orig")
    tmp = tmp_path / "video.mp4.tmp"
    tmp.write_text("new")

    with patch("src.replace.os.replace", side_effect=OSError("boom")):
        with pytest.raises(OSError, match="boom"):
            replace_inplace(tmp, dest)

    assert not tmp.exists()
    assert dest.read_text() == "orig"


# -- exact-match extension (bug case, all platforms) -----------------------

def test_exact_match_ext_keeps_file(tmp_path):
    """video.mp4 + new_ext '.mp4': same name, must NOT be unlinked."""
    dest, tmp = _make_pair(tmp_path, "video.mp4")

    result = replace_inplace(tmp, dest, new_ext=".mp4")

    assert result == dest
    assert dest.exists(), "compressed file was deleted (the bug)"
    assert dest.read_text() == "COMPRESSED"
    assert not tmp.exists()


def test_exact_match_ext_image(tmp_path):
    dest, tmp = _make_pair(tmp_path, "photo.jpg")

    result = replace_inplace(tmp, dest, new_ext=".jpg")

    assert result == dest
    assert dest.exists()
    assert dest.read_text() == "COMPRESSED"


# -- case-only difference ---------------------------------------------------

@pytest.fixture
def same_file_rename():
    with patch("src.replace._is_same_file", return_value=True):
        yield


def test_case_only_video(tmp_path):
    """video.MP4 + new_ext '.mp4' on Windows: one file, must survive."""
    dest, tmp = _make_pair(tmp_path, "video.MP4")

    result = replace_inplace(tmp, dest, new_ext=".mp4")

    assert result == tmp_path / "video.mp4"
    assert (tmp_path / "video.mp4").exists()
    assert (tmp_path / "video.mp4").read_text() == "COMPRESSED"
    assert {path.name for path in tmp_path.iterdir()} == {"video.mp4"}
    assert not tmp.exists()


def test_case_only_reverse(tmp_path):
    """video.mp4 + new_ext '.MP4' on Windows: one file, must survive."""
    dest, tmp = _make_pair(tmp_path, "video.mp4")

    result = replace_inplace(tmp, dest, new_ext=".MP4")

    assert result == tmp_path / "video.MP4"
    assert (tmp_path / "video.MP4").exists()
    assert (tmp_path / "video.MP4").read_text() == "COMPRESSED"
    assert {path.name for path in tmp_path.iterdir()} == {"video.MP4"}


def test_case_only_image(tmp_path):
    """photo.JPG + new_ext '.jpg' on Windows: one file, must survive."""
    dest, tmp = _make_pair(tmp_path, "photo.JPG")

    result = replace_inplace(tmp, dest, new_ext=".jpg")

    assert result == tmp_path / "photo.jpg"
    assert (tmp_path / "photo.jpg").exists()
    assert (tmp_path / "photo.jpg").read_text() == "COMPRESSED"
    assert {path.name for path in tmp_path.iterdir()} == {"photo.jpg"}


# -- case-sensitive filesystem: true rename (Linux behaviour) ---------------

def test_case_only_collision_preserves_two_files(tmp_path):
    dest, tmp = _make_pair(tmp_path, "photo.JPG")
    target = tmp_path / "photo.jpg"
    if target.exists():
        pytest.skip("Directory cannot store both spellings as separate files")
    target.write_text("OTHER")

    with pytest.raises(FileExistsError, match="Output already exists"):
        replace_inplace(tmp, dest, new_ext=".jpg")

    assert dest.read_text() == "ORIGINAL"
    assert target.read_text() == "OTHER"
    assert not tmp.exists()


# -- failure paths in the same-file branch ----------------------------------

def test_same_file_swap_failure_preserves_original(tmp_path, same_file_rename):
    """If the content swap fails after the case-only rename, the original
    data must still be on disk (under the new name) and tmp cleaned up."""
    dest, tmp = _make_pair(tmp_path, "video.MP4")

    import os as _os
    real_replace = _os.replace  # capture before patching
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:  # the content swap fails
            raise OSError("disk full")
        return real_replace(src, dst)

    with patch("src.replace.os.replace", side_effect=flaky_replace):
        with pytest.raises(OSError, match="disk full"):
            replace_inplace(tmp, dest, new_ext=".mp4")

    # Original content preserved under the new name, tmp cleaned up.
    assert (tmp_path / "video.mp4").exists()
    assert (tmp_path / "video.mp4").read_text() == "ORIGINAL"
    assert {path.name for path in tmp_path.iterdir()} == {"video.mp4"}
    assert not tmp.exists()


def test_same_file_rename_failure_no_change(tmp_path, same_file_rename):
    """If the case-only rename itself fails, nothing may change."""
    dest, tmp = _make_pair(tmp_path, "video.MP4")

    import os as _os
    real_replace = _os.replace  # capture before patching
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:  # the case-only rename fails
            raise OSError("access denied")
        return real_replace(src, dst)

    with patch("src.replace.os.replace", side_effect=flaky_replace):
        with pytest.raises(OSError, match="access denied"):
            replace_inplace(tmp, dest, new_ext=".mp4")

    assert dest.exists()
    assert dest.read_text() == "ORIGINAL"
    assert {path.name for path in tmp_path.iterdir()} == {"video.MP4"}
    assert not tmp.exists()


# -- custom output name (new_name) -------------------------------------------

def test_new_name_custom(tmp_path):
    """new_name moves the file to an arbitrary name in the same dir."""
    dest, tmp = _make_pair(tmp_path, "photo.png")

    result = replace_inplace(tmp, dest, new_name="my_photo_final.jpg")

    assert result == tmp_path / "my_photo_final.jpg"
    assert (tmp_path / "my_photo_final.jpg").read_text() == "COMPRESSED"
    assert not dest.exists()
    assert not tmp.exists()


def test_new_name_same_as_dest(tmp_path):
    """Template producing the original name: same-file branch, no unlink."""
    dest, tmp = _make_pair(tmp_path, "video.mp4")

    result = replace_inplace(tmp, dest, new_name="video.mp4")

    assert result == dest
    assert dest.exists(), "compressed file was deleted"
    assert dest.read_text() == "COMPRESSED"


def test_new_name_case_only(tmp_path):
    """new_name differing only by case on Windows: same file, must survive."""
    dest, tmp = _make_pair(tmp_path, "CLIP.MP4")

    result = replace_inplace(tmp, dest, new_name="clip.mp4")

    assert (tmp_path / "clip.mp4").exists()
    assert (tmp_path / "clip.mp4").read_text() == "COMPRESSED"
    assert {path.name for path in tmp_path.iterdir()} == {"clip.mp4"}


def test_new_name_wins_over_new_ext(tmp_path):
    """When both are given, new_name takes precedence."""
    dest, tmp = _make_pair(tmp_path, "video.mp4")

    result = replace_inplace(tmp, dest, new_ext=".mkv", new_name="renamed.webm")

    assert result == tmp_path / "renamed.webm"
    assert (tmp_path / "renamed.webm").read_text() == "COMPRESSED"
    assert not dest.exists()
    assert not (tmp_path / "video.mkv").exists()


# -- _is_same_file helper ----------------------------------------------------

def test_is_same_file_exact(tmp_path):
    p = tmp_path / "a.mp4"
    p.write_text("x")
    assert _is_same_file(p, p)
    assert _is_same_file(p, tmp_path / "a.mp4")


def test_is_same_file_different_ext(tmp_path):
    p = tmp_path / "a.mp4"
    p.write_text("x")
    assert not _is_same_file(p, tmp_path / "a.mkv")


def test_is_same_file_follows_directory_case_sensitivity(tmp_path):
    p = tmp_path / "a.MP4"
    p.write_text("x")
    other_spelling = tmp_path / "a.mp4"
    same_entry = other_spelling.exists()
    if not same_entry:
        other_spelling.write_text("y")
    assert _is_same_file(p, other_spelling) == same_entry
