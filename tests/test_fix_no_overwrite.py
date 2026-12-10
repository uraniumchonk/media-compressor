"""The replace step never overwrites a different existing file and keeps
template names inside the source folder (rv-media-compressor FIXES #6).
Runs in tmp_path only; images are made with Pillow, no ffmpeg."""
from __future__ import annotations

from unittest.mock import MagicMock

import PIL.Image
import pytest

from src.models import FileItem, Settings
from src.pipeline import run_pipeline
from src.replace import replace_inplace


def _settings(**kw) -> Settings:
    base = dict(video_codec="h264_nvenc", container="keep", quality="balanced",
                image_out="keep", image_quality=85,
                video_workers=2, image_workers=2, backup=False, recursive=True,
                skip_larger=False)
    base.update(kw)
    return Settings(**base)


def test_replace_refuses_existing_target(tmp_path):
    dest = tmp_path / "photo.png"; dest.write_text("ORIGINAL")
    tmp = tmp_path / "photo_1234abcd_tmp.png"; tmp.write_text("COMPRESSED")
    existing = tmp_path / "a_small.jpg"; existing.write_text("USER")

    with pytest.raises(FileExistsError):
        replace_inplace(tmp, dest, new_name="a_small.jpg")

    assert existing.read_text() == "USER"
    assert dest.read_text() == "ORIGINAL"
    assert not tmp.exists()


def test_replace_rejects_escape(tmp_path):
    dest = tmp_path / "photo.png"; dest.write_text("ORIGINAL")
    for name in ("../evil.jpg", str(tmp_path.parent / "evil.jpg")):
        tmp = tmp_path / "photo_1234abcd_tmp.png"; tmp.write_text("COMPRESSED")
        with pytest.raises(ValueError):
            replace_inplace(tmp, dest, new_name=name)
        assert not tmp.exists()
    assert dest.read_text() == "ORIGINAL"
    assert not (tmp_path.parent / "evil.jpg").exists()


def test_same_file_rename_still_works(tmp_path):
    """photo.jpg -> photo.jpg (same name) is the in-place path, not a collision."""
    dest = tmp_path / "photo.jpg"; dest.write_text("ORIGINAL")
    tmp = tmp_path / "photo_1234abcd_tmp.jpg"; tmp.write_text("COMPRESSED")
    assert replace_inplace(tmp, dest, new_ext=".jpg") == dest
    assert dest.read_text() == "COMPRESSED"


def test_pipeline_refuses_to_overwrite_existing_target(tmp_path):
    """a.png -> jpg while the user's a.jpg exists: a.png fails, both stay."""
    src = tmp_path / "a.png"
    PIL.Image.new("RGB", (60, 60), (10, 120, 200)).save(src, "PNG")
    existing = tmp_path / "a.jpg"; existing.write_bytes(b"USER-JPG-DATA")
    items = [FileItem(src, "image", src.stat().st_size)]

    result = run_pipeline(items, _settings(image_out="jpg", image_workers=1),
                          progress_cb=MagicMock(), log_cb=MagicMock())

    assert result["failed"] == 1
    assert existing.read_bytes() == b"USER-JPG-DATA"
    assert src.exists()


def test_two_sources_one_output_name(tmp_path):
    """a.png and a.webp both converted to jpg in one run (two workers): one
    becomes a.jpg, the other fails and keeps its source. HEAD wrote both to
    a.jpg and deleted both sources, so one picture was lost."""
    png, webp = tmp_path / "a.png", tmp_path / "a.webp"
    PIL.Image.new("RGB", (64, 64), (200, 10, 10)).save(png, "PNG")
    PIL.Image.new("RGB", (64, 64), (10, 200, 10)).save(webp, "WEBP")
    items = [FileItem(png, "image", png.stat().st_size),
             FileItem(webp, "image", webp.stat().st_size)]

    result = run_pipeline(items, _settings(image_out="jpg", image_workers=2),
                          progress_cb=MagicMock(), log_cb=MagicMock())

    assert result["success"] == 1 and result["failed"] == 1
    assert (tmp_path / "a.jpg").exists()
    failed = [i for i in items if i.status == "failed"][0]
    assert failed.path.exists(), "the source that lost the race was deleted"
