"""Temp files of the pipeline: unique names, removed on failure or cancel.

From the 2026-11-29 review (rv-media-compressor FIXES #1 and #4). No network,
no ffmpeg run: compress steps are mocked and everything stays in tmp_path.
"""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.cancel import CancelledError
from src.models import FileItem, Settings
from src.pipeline import run_pipeline


def _settings(**kw) -> Settings:
    base = dict(video_codec="h264_nvenc", container="keep", quality="balanced",
                image_out="keep", image_quality=85,
                video_workers=2, image_workers=2, backup=False, recursive=True,
                skip_larger=False)
    base.update(kw)
    return Settings(**base)


def _consuming_replace(tmp, dest, new_ext=None, new_name=None, *, overwrite=True):
    """replace_inplace stand-in that consumes the temp file like the real one."""
    os.replace(tmp, dest)
    return dest


def _video_mocks(compress_side_effect) -> dict:
    return dict(
        find_ffmpeg=MagicMock(return_value="/usr/bin/ffmpeg"),
        probe=MagicMock(return_value={"audio_codec": "aac",
                                      "video_bitrate": 8_000_000}),
        compress_video=MagicMock(side_effect=compress_side_effect),
        replace_inplace=MagicMock(side_effect=_consuming_replace),
    )


def _tmp_leftovers(folder: Path, keep=()) -> list[Path]:
    return [p for p in folder.iterdir() if p.stem.endswith("_tmp") and p not in keep]


def test_tmp_names_never_collide(tmp_path):
    """clip.mp4 + clip.MP4 converted to mp4: HEAD gave both 'clip_tmp.mp4'."""
    v1 = tmp_path / "clip.mp4"; v1.write_bytes(b"x" * 100)
    v2 = tmp_path / "clip.MP4"; v2.write_bytes(b"x" * 100)
    items = [FileItem(v1, "video", 100), FileItem(v2, "video", 100)]
    dsts: list[Path] = []

    def _cv(src, dst, *a, **k):
        dsts.append(dst)
        dst.write_bytes(b"x" * 50)

    with patch.multiple("src.pipeline", **_video_mocks(_cv)):
        run_pipeline(items, _settings(container="mp4"),
                     progress_cb=MagicMock(), log_cb=MagicMock())

    assert len(dsts) == 2
    assert len(set(dsts)) == 2, f"temp paths collided: {dsts}"
    assert all(d.stem.endswith("_tmp") for d in dsts)   # scanner still hides orphans
    assert _tmp_leftovers(tmp_path) == []


def test_tmp_never_overwrites_user_file(tmp_path):
    """A user's own 'clip_tmp.mp4' must not be used or overwritten as the temp file."""
    src = tmp_path / "clip.mp4"; src.write_bytes(b"x" * 100)
    user_file = tmp_path / "clip_tmp.mp4"; user_file.write_bytes(b"USER-FILE")

    def _cv(src, dst, *a, **k):
        dst.write_bytes(b"x" * 50)

    with patch.multiple("src.pipeline", **_video_mocks(_cv)):
        result = run_pipeline([FileItem(src, "video", 100)], _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())

    assert result["success"] == 1
    assert user_file.read_bytes() == b"USER-FILE"
    assert _tmp_leftovers(tmp_path, keep=(user_file,)) == []


@pytest.mark.parametrize("exc, status", [(RuntimeError("ffmpeg failed"), "failed"),
                                         (CancelledError("cancelled"), "cancelled")])
def test_failed_or_cancelled_video_leaves_no_tmp(tmp_path, exc, status):
    src = tmp_path / "clip.mp4"; src.write_bytes(b"x" * 100)
    items = [FileItem(src, "video", 100)]

    def _cv(src, dst, *a, **k):
        dst.write_bytes(b"partial")
        raise exc

    with patch.multiple("src.pipeline", **_video_mocks(_cv)):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())

    assert result[status] == 1
    assert items[0].status == status
    assert _tmp_leftovers(tmp_path) == []
    assert src.read_bytes() == b"x" * 100


def test_failed_image_leaves_no_tmp(tmp_path):
    src = tmp_path / "photo.png"; src.write_bytes(b"x" * 100)
    items = [FileItem(src, "image", 100)]

    def _ci(src, dst, *a, **k):
        dst.write_bytes(b"partial")
        raise RuntimeError("pillow failed")

    with patch.multiple("src.pipeline", compress_image=MagicMock(side_effect=_ci),
                        replace_inplace=MagicMock(side_effect=_consuming_replace)):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())

    assert result["failed"] == 1
    assert _tmp_leftovers(tmp_path) == []


def test_failure_after_compress_leaves_no_tmp(tmp_path):
    """The backup step (in _finish, before the replace) fails: the finished
    temp file must not stay behind either."""
    src = tmp_path / "clip.mp4"; src.write_bytes(b"x" * 100)
    items = [FileItem(src, "video", 100)]

    def _cv(src, dst, *a, **k):
        dst.write_bytes(b"x" * 50)

    with patch.multiple("src.pipeline", **_video_mocks(_cv),
                        backup_file=MagicMock(side_effect=OSError("disk full"))):
        result = run_pipeline(items, _settings(backup=True),
                              progress_cb=MagicMock(), log_cb=MagicMock())

    assert result["failed"] == 1
    assert _tmp_leftovers(tmp_path) == []
    assert src.read_bytes() == b"x" * 100


def test_cleanup_error_keeps_the_original_error(tmp_path):
    """If removing the temp file fails, the item is still reported with the
    error that stopped it (a cancel stays a cancel)."""
    src = tmp_path / "clip.mp4"; src.write_bytes(b"x" * 100)
    items = [FileItem(src, "video", 100)]
    real_unlink = Path.unlink

    def _cv(src, dst, *a, **k):
        dst.write_bytes(b"partial")
        raise CancelledError("cancelled")

    def _unlink(self, *a, **k):
        if self.stem.endswith("_tmp"):
            raise PermissionError("locked by another program")
        return real_unlink(self, *a, **k)

    with patch.multiple("src.pipeline", **_video_mocks(_cv)), \
            patch.object(Path, "unlink", _unlink):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())

    assert result["cancelled"] == 1
    assert items[0].status == "cancelled"
