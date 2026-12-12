"""images: Pillow compression contracts (v1 parity), real images."""
from __future__ import annotations

import os
from pathlib import Path

import PIL.Image
import pytest
from PIL import PngImagePlugin

from mc import images
from mc.errors import ImageFormatError, ToolNotFound


def _noisy_rgb(size=(96, 96)) -> PIL.Image.Image:
    return PIL.Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))


# -- single-frame ---------------------------------------------------------------

def test_png_keep_is_lossless(tmp_path):
    src = tmp_path / "a.png"
    _noisy_rgb().save(src)
    dst = tmp_path / "a_out.png"
    images.compress_image(src, dst, "keep", 95)
    with PIL.Image.open(src) as o, PIL.Image.open(dst) as n:
        assert n.format == "PNG"
        assert n.tobytes() == o.tobytes()      # lossless roundtrip


def test_jpeg_flattens_transparency_to_white(tmp_path):
    src = tmp_path / "t.png"
    PIL.Image.new("RGBA", (32, 32), (255, 0, 0, 0)).save(src)  # transparent
    dst = tmp_path / "t.jpg"
    images.compress_image(src, dst, "jpg", 90)
    with PIL.Image.open(dst) as img:
        assert img.getpixel((0, 0)) == (255, 255, 255)


def test_jpeg_quality_changes_size(tmp_path):
    src = tmp_path / "n.png"
    _noisy_rgb().save(src)
    hi, lo = tmp_path / "hi.jpg", tmp_path / "lo.jpg"
    images.compress_image(src, hi, "jpg", 95)
    images.compress_image(src, lo, "jpg", 10)
    assert lo.stat().st_size < hi.stat().st_size


def test_webp_output(tmp_path):
    src = tmp_path / "a.png"
    _noisy_rgb().save(src)
    dst = tmp_path / "a.webp"
    images.compress_image(src, dst, "webp", 80)
    with PIL.Image.open(dst) as img:
        assert img.format == "WEBP"


def test_png_lossy_quantizes_to_palette(tmp_path):
    src = tmp_path / "n.png"
    _noisy_rgb().save(src)
    dst = tmp_path / "n_p.png"
    images.compress_image(src, dst, "keep", 95, png_lossy=5)
    with PIL.Image.open(dst) as img:
        assert img.mode == "P"
    assert dst.stat().st_size < src.stat().st_size


def test_png_lossy_keeps_alpha(tmp_path):
    src = tmp_path / "a.png"
    PIL.Image.new("RGBA", (32, 32), (10, 200, 10, 128)).save(src)
    dst = tmp_path / "a_p.png"
    images.compress_image(src, dst, "keep", 95, png_lossy=3)
    with PIL.Image.open(dst) as out:
        assert "A" in out.getbands()
        assert out.convert("RGBA").getpixel((0, 0))[3] == 128


def test_png_text_metadata_preserved_and_strippable(tmp_path):
    src = tmp_path / "m.png"
    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_text("Software", "mc-test")
    PIL.Image.new("RGB", (16, 16), (1, 2, 3)).save(src, pnginfo=pnginfo)

    kept = tmp_path / "kept.png"
    images.compress_image(src, kept, "keep", 95)
    with PIL.Image.open(kept) as img:
        assert img.info.get("Software") == "mc-test"

    stripped = tmp_path / "stripped.png"
    images.compress_image(src, stripped, "keep", 95, remove_metadata=True)
    with PIL.Image.open(stripped) as img:
        assert "Software" not in img.info


def test_strip_metadata_keeps_p_mode_pixels(tmp_path):
    # A frombytes-based strip would lose the palette -> all-black image.
    src = tmp_path / "p.png"
    PIL.Image.new("RGB", (16, 16), (200, 30, 90)).convert("P").save(src)
    dst = tmp_path / "p_out.png"
    images.compress_image(src, dst, "keep", 95)
    with PIL.Image.open(src) as o, PIL.Image.open(dst) as n:
        assert n.convert("RGB").tobytes() == o.convert("RGB").tobytes()


def test_bmp_keep(tmp_path):
    src = tmp_path / "b.bmp"
    PIL.Image.new("RGB", (16, 16), (9, 9, 9)).save(src)
    dst = tmp_path / "b_out.bmp"
    images.compress_image(src, dst, "keep", 95)
    with PIL.Image.open(dst) as img:
        assert img.format == "BMP"


# -- multi-frame ------------------------------------------------------------------

def _animated_gif(path: Path, frames: int = 3, size=(24, 24)) -> None:
    # RGB frames: the GIF encoder builds a real palette per frame. (Frames
    # from Image.new("P") without palette data collapse to one frame on
    # Pillow 13 — the encoder sees identical empty-palette frames.)
    imgs = [PIL.Image.new("RGB", size, (i * 60, i * 30, 200))
            for i in range(frames)]
    imgs[0].save(path, save_all=True, append_images=imgs[1:],
                 duration=100, loop=0)


def _animated_png(path: Path, frames: int = 2) -> None:
    imgs = [_noisy_rgb((24, 24)) for _ in range(frames)]
    imgs[0].save(path, save_all=True, append_images=imgs[1:], duration=80)


def _multipage_tiff(path: Path, pages: int = 3) -> None:
    imgs = [PIL.Image.new("RGB", (16, 16), (i * 50, 0, 0)) for i in range(pages)]
    imgs[0].save(path, save_all=True, append_images=imgs[1:])


def test_gif_keep_preserves_frames_and_loop(tmp_path):
    src = tmp_path / "anim.gif"
    _animated_gif(src)
    dst = tmp_path / "anim_out.gif"
    images.compress_image(src, dst, "keep", 95)
    with PIL.Image.open(dst) as img:
        assert img.n_frames == 3
        assert img.info.get("loop") == 0


def test_gif_to_png_refused(tmp_path):
    src = tmp_path / "anim.gif"
    _animated_gif(src)
    with pytest.raises(ImageFormatError, match="lose frames"):
        images.compress_image(src, tmp_path / "anim.png", "png", 95)


def test_animated_png_lossless_ok_lossy_refused(tmp_path):
    src = tmp_path / "anim.png"
    _animated_png(src)
    dst = tmp_path / "anim_out.png"
    images.compress_image(src, dst, "keep", 95)          # lossless: ok
    with PIL.Image.open(dst) as img:
        assert img.n_frames == 2
    with pytest.raises(ImageFormatError, match="Lossy"):
        images.compress_image(src, tmp_path / "anim_l.png", "keep", 95,
                              png_lossy=5)


def test_tiff_multipage_keep(tmp_path):
    src = tmp_path / "pages.tif"
    _multipage_tiff(src)
    dst = tmp_path / "pages_out.tif"
    images.compress_image(src, dst, "keep", 95)
    with PIL.Image.open(dst) as img:
        assert img.n_frames == 3


def test_tiff_to_png_refused(tmp_path):
    src = tmp_path / "pages.tif"
    _multipage_tiff(src, pages=2)
    with pytest.raises(ImageFormatError, match="lose frames"):
        images.compress_image(src, tmp_path / "x.png", "png", 95)


# -- HEIC / errors ---------------------------------------------------------------

def test_heic_without_plugin_raises(tmp_path, monkeypatch):
    src = tmp_path / "x.heic"
    src.write_bytes(b"not really heic")
    monkeypatch.setattr(images, "register_heif_opener", None)
    with pytest.raises(ToolNotFound, match="pillow-heif"):
        images.compress_image(src, tmp_path / "x.png", "png", 95)


def test_heic_roundtrip_with_plugin(tmp_path):
    if images.register_heif_opener is None:
        pytest.skip("pillow-heif not installed")
    src = tmp_path / "a.heic"
    _noisy_rgb((64, 64)).save(src, "HEIF")
    dst = tmp_path / "a_out.heic"
    images.compress_image(src, dst, "keep", 95)
    with PIL.Image.open(dst) as img:
        assert img.format == "HEIF"


def test_unsupported_out_format(tmp_path):
    src = tmp_path / "a.png"
    _noisy_rgb().save(src)
    with pytest.raises(ImageFormatError, match="out_format"):
        images.compress_image(src, tmp_path / "a.bmp", "bmp", 95)


def test_unsupported_source_format_on_keep(tmp_path):
    src = tmp_path / "a.xyz"
    src.write_bytes(b"?")
    with pytest.raises(ImageFormatError, match="source format"):
        images.compress_image(src, tmp_path / "a_out", "keep", 95)
