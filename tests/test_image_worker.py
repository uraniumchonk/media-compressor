"""Tests for src.image_worker: image compression via Pillow."""
from pathlib import Path

import PIL.Image
import pytest

from src.image_worker import compress_image


def _make_rgb(size=(100, 100)):
    return PIL.Image.new("RGB", size, (200, 30, 30))


@pytest.mark.parametrize("suffix", ["gif", "webp", "tif"])
def test_keep_original_preserves_frames_and_pages(tmp_path, suffix):
    source = tmp_path / f"source.{suffix}"
    output = tmp_path / f"output.{suffix}"
    first = _make_rgb()
    second = PIL.Image.new("RGB", first.size, (30, 30, 200))
    first.save(source, save_all=True, append_images=[second], duration=[130, 240], loop=2)

    compress_image(source, output, out_format="keep", quality=80)

    with PIL.Image.open(output) as saved:
        assert saved.n_frames == 2
        if suffix != "tif":
            assert saved.info["loop"] == 2
        for index, expected_duration in enumerate((130, 240)):
            saved.seek(index)
            saved.load()
            if suffix != "tif":
                assert saved.info["duration"] == expected_duration
        assert saved.convert("RGB").getpixel((30, 30))[2] > 160

    with pytest.raises(ValueError, match="lose frames or pages"):
        compress_image(source, tmp_path / "output.jpg", out_format="jpg", quality=80)
    assert not (tmp_path / "output.jpg").exists()


def test_jpg_compression(tmp_path: Path):
    src = tmp_path / "src.jpg"
    dst = tmp_path / "dst.jpg"
    _make_rgb().save(src, "JPEG", quality=95)

    compress_image(src, dst, out_format="jpg", quality=50)

    assert dst.exists()
    assert dst.stat().st_size < src.stat().st_size
    with PIL.Image.open(dst) as img:
        assert img.format == "JPEG"


def test_png_lossless(tmp_path: Path):
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.png"
    _make_rgb().save(src, "PNG")

    compress_image(src, dst, out_format="png", quality=90)

    assert dst.exists()
    with PIL.Image.open(dst) as img:
        assert img.format == "PNG"
        assert img.size == (100, 100)


def test_rgba_to_jpg(tmp_path: Path):
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.jpg"
    rgba = PIL.Image.new("RGBA", (100, 100), (0, 128, 255, 128))
    rgba.save(src, "PNG")

    compress_image(src, dst, out_format="jpg", quality=80)

    assert dst.exists()
    with PIL.Image.open(dst) as img:
        assert img.format == "JPEG"
        assert img.mode == "RGB"


def test_keep_format(tmp_path: Path):
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.png"
    _make_rgb().save(src, "PNG")

    compress_image(src, dst, out_format="keep", quality=90)

    assert dst.exists()
    with PIL.Image.open(dst) as img:
        assert img.format == "PNG"


def test_webp(tmp_path: Path):
    src = tmp_path / "src.webp"
    dst = tmp_path / "dst.webp"
    _make_rgb().save(src, "WEBP")

    compress_image(src, dst, out_format="webp", quality=70)

    assert dst.exists()
    with PIL.Image.open(dst) as img:
        assert img.format == "WEBP"


def test_unknown_out_format_raises(tmp_path: Path):
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.png"
    _make_rgb().save(src, "PNG")

    with pytest.raises(ValueError):
        compress_image(src, dst, out_format="tiff", quality=90)


def _make_png_with_metadata(path: Path) -> None:
    """Save a PNG with tEXt metadata (artist/source), like gallery-dl output."""
    import PIL.PngImagePlugin
    img = _make_rgb()
    pnginfo = PIL.PngImagePlugin.PngInfo()
    pnginfo.add_text("artist", "TESTARTIST")
    pnginfo.add_text("source", "https://example.com/123")
    img.save(path, "PNG", pnginfo=pnginfo)


def test_remove_metadata_png(tmp_path: Path):
    """PNG tEXt metadata (artist/source) should be stripped."""
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.png"
    _make_png_with_metadata(src)

    # Sanity: source actually has tEXt metadata
    with PIL.Image.open(src) as s:
        assert s.info.get("artist") == "TESTARTIST"
        assert s.info.get("source") == "https://example.com/123"

    compress_image(src, dst, out_format="png", quality=90,
                   remove_metadata=True)

    with PIL.Image.open(dst) as d:
        assert d.info.get("artist") is None
        assert d.info.get("source") is None


def test_keep_metadata_default(tmp_path: Path):
    """Without remove_metadata, PNG tEXt is preserved."""
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.png"
    _make_png_with_metadata(src)

    compress_image(src, dst, out_format="png", quality=90)

    with PIL.Image.open(dst) as d:
        assert d.info.get("artist") == "TESTARTIST"


def test_png_lossy_smaller(tmp_path: Path):
    """A lossy (quantized) PNG should be smaller than the lossless source
    for a colorful image, and still be a valid PNG."""
    import random
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.png"
    # Colorful noise image: many colors, compresses poorly as lossless PNG.
    random.seed(42)
    img = PIL.Image.new("RGB", (120, 120))
    img.putdata([(random.randrange(256), random.randrange(256),
                 random.randrange(256)) for _ in range(120 * 120)])
    img.save(src, "PNG")

    # Lossless baseline
    base = tmp_path / "base.png"
    compress_image(src, base, "png", 90)
    # Lossy strength 9 (fewest colors)
    compress_image(src, dst, "png", 90, png_lossy=9)

    assert dst.exists()
    with PIL.Image.open(dst) as d:
        assert d.format == "PNG"
    # Strong quantization should shrink the file.
    assert dst.stat().st_size < base.stat().st_size


def test_png_lossy_strip_metadata_not_black(tmp_path: Path):
    """Regression: lossy quantize + metadata strip must NOT produce an
    all-black image. frombytes/tobytes dropped the P-mode palette."""
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.png"
    img = PIL.Image.new("RGB", (50, 50))
    for x in range(50):
        for y in range(50):
            img.putpixel((x, y), (x * 5, y * 5, 100))
    img.save(src, "PNG")

    compress_image(src, dst, "png", 90, remove_metadata=True, png_lossy=1)

    with PIL.Image.open(dst) as d:
        r, g, b = d.convert("RGB").getpixel((10, 10))
    assert not (r == 0 and g == 0 and b == 0), "output image is black!"
    # Should be reasonably close to the original pixel (50, 50, 100).
    assert abs(r - 50) < 30 and abs(g - 50) < 30 and abs(b - 100) < 30


def test_strip_metadata_preserves_palette(tmp_path: Path):
    """P-mode source + remove_metadata must keep its palette (not black)."""
    src = tmp_path / "src.png"
    dst = tmp_path / "dst.png"
    img = PIL.Image.new("P", (50, 50))
    pal = []
    for i in range(256):
        pal += [i, i, i]
    img.putpalette(pal)
    for x in range(50):
        for y in range(50):
            img.putpixel((x, y), (x * 5) % 256)
    img.save(src, "PNG")

    compress_image(src, dst, "png", 90, remove_metadata=True)

    with PIL.Image.open(dst) as d:
        r, g, b = d.convert("RGB").getpixel((10, 10))
    assert (r, g, b) == (50, 50, 50), f"palette lost, got {(r, g, b)}"
