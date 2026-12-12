"""Multi-frame images (animated GIF/WebP, multi-page TIFF) keep every frame
when the output format is preserved, and are refused when the conversion
would lose frames (rv-media-compressor FIXES #3; behaviour upgraded by the
_save_multiframe support merged from PR #1). Runs in tmp_path only."""
from __future__ import annotations

from unittest.mock import MagicMock

import PIL.Image
import pytest

from src.image_worker import compress_image
from src.models import FileItem, Settings
from src.pipeline import run_pipeline


def _frames(n):
    return [PIL.Image.new("RGB", (20, 20), (i * 60, 0, 0)) for i in range(n)]


def _save_multi(path, fmt, n=3):
    f = _frames(n)
    f[0].save(path, fmt, save_all=True, append_images=f[1:])


def _settings(**kw):
    base = dict(video_codec="h264_nvenc", container="keep", quality="balanced",
                image_out="keep", image_quality=85, video_workers=1,
                image_workers=1, backup=False, recursive=True, skip_larger=False)
    base.update(kw)
    return Settings(**base)


@pytest.mark.parametrize("name, fmt", [("anim.gif", "GIF"), ("anim.webp", "WEBP"),
                                       ("scan.tif", "TIFF")])
def test_multi_frame_kept_when_format_preserved(tmp_path, name, fmt):
    src = tmp_path / name
    _save_multi(src, fmt)
    dst = tmp_path / ("out" + src.suffix)
    compress_image(src, dst, out_format="keep", quality=90)
    assert dst.exists()
    with PIL.Image.open(dst) as img:
        assert img.n_frames == 3


def test_multi_frame_conversion_refused(tmp_path):
    """Converting an animation to another format would drop frames."""
    src = tmp_path / "anim.gif"
    _save_multi(src, "GIF")
    dst = tmp_path / "out.jpg"
    with pytest.raises(ValueError, match="lose frames"):
        compress_image(src, dst, out_format="jpg", quality=90)
    assert not dst.exists()
    with PIL.Image.open(src) as img:
        assert img.n_frames == 3


def test_multi_frame_lossy_png_refused(tmp_path):
    src = tmp_path / "anim.png"
    _save_multi(src, "PNG")
    dst = tmp_path / "out.png"
    with pytest.raises(ValueError, match="Lossy PNG"):
        compress_image(src, dst, out_format="png", quality=90, png_lossy=4)
    assert not dst.exists()


def test_single_frame_gif_still_compressed(tmp_path):
    src = tmp_path / "still.gif"
    PIL.Image.new("RGB", (20, 20), (1, 2, 3)).save(src, "GIF")
    dst = tmp_path / "out.gif"
    compress_image(src, dst, out_format="keep", quality=90)
    assert dst.exists()


def test_animated_gif_pipeline_keeps_frames(tmp_path):
    src = tmp_path / "anim.gif"
    _save_multi(src, "GIF")
    items = [FileItem(src, "image", src.stat().st_size)]

    result = run_pipeline(items, _settings(), progress_cb=MagicMock(), log_cb=MagicMock())

    assert result["success"] == 1
    with PIL.Image.open(src) as img:  # replaced in place, still animated
        assert img.n_frames == 3


def test_animated_conversion_fails_pipeline_source_kept(tmp_path):
    src = tmp_path / "anim.gif"
    _save_multi(src, "GIF")
    items = [FileItem(src, "image", src.stat().st_size)]

    result = run_pipeline(items, _settings(image_out="jpg"),
                          progress_cb=MagicMock(), log_cb=MagicMock())

    assert result["failed"] == 1
    assert items[0].status == "failed"
    with PIL.Image.open(src) as img:
        assert img.n_frames == 3
    assert [p for p in tmp_path.iterdir() if p.stem.endswith("_tmp")] == []
