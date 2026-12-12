"""Image compression via Pillow for Media Compressor."""
from __future__ import annotations

from pathlib import Path

import PIL.Image

try:
    from pillow_heif import register_heif_opener
except ImportError:
    register_heif_opener = None
else:
    register_heif_opener()

_SUFFIX_FORMAT = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".webp": "WEBP",
    ".bmp": "BMP",
    ".gif": "GIF",
    ".tiff": "TIFF",
    ".tif": "TIFF",
    ".avif": "AVIF",
    ".heic": "HEIF",
    ".heif": "HEIF",
}


def _target_format(src: Path, out_format: str) -> str:
    if out_format == "png":
        return "PNG"
    if out_format == "jpg":
        return "JPEG"
    if out_format == "webp":
        return "WEBP"
    if out_format == "keep":
        fmt = _SUFFIX_FORMAT.get(src.suffix.lower())
        if fmt is None:
            raise ValueError(f"unsupported source format: {src.suffix!r}")
        return fmt
    raise ValueError(f"unsupported out_format: {out_format!r}")


def _to_rgb(img: PIL.Image.Image) -> PIL.Image.Image:
    """Flatten RGBA/LA/P images onto a white RGB background for JPEG."""
    if img.mode == "P":
        img = img.convert("RGBA")
    if img.mode in ("RGBA", "LA"):
        background = PIL.Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[-1])
        return background
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _strip_metadata(img: PIL.Image.Image) -> PIL.Image.Image:
    """Return a pixel-identical image with no embedded metadata.

    Only meaningful for PNG (tEXt/iCCP chunks such as artist/source from
    gallery-dl). Other formats are left as-is.

    NOTE: must use copy() + clear info, NOT frombytes/tobytes — rebuilding
    from raw bytes loses the palette on P-mode (indexed) images, producing
    an all-black image.
    """
    clean = img.copy()
    clean.info = {}
    return clean


def _pnginfo_from(img: PIL.Image.Image) -> "PIL.PngImagePlugin.PngInfo":
    """Rebuild a PngInfo from the image's loaded tEXt info (str values only)."""
    from PIL import PngImagePlugin
    pnginfo = PngImagePlugin.PngInfo()
    for k, v in img.info.items():
        if isinstance(k, str) and isinstance(v, str):
            pnginfo.add_text(k, v)
    return pnginfo


# PNG lossy strength -> palette size (fewer colors = more compression).
# strength 1 = mildest (256 colors, near-lossless), 9 = strongest (16 colors).
_PNG_LOSSY_COLORS = {
    1: 256, 2: 192, 3: 128, 4: 96, 5: 64, 6: 48, 7: 32, 8: 24, 9: 16,
}


def _quantize_png(img: PIL.Image.Image, strength: int) -> PIL.Image.Image:
    """Reduce a PNG to a palette (lossy) using PIL's quantizer.

    Handles alpha by quantizing RGB onto a white background and keeping the
    alpha channel, or simply quantizing the RGB image. Returns a "P" (palette)
    mode image which compresses much smaller than full-color RGB PNG.
    """
    colors = _PNG_LOSSY_COLORS.get(strength, 64)
    # Ensure we have a mode quantize() can handle.
    if img.mode == "P":
        img = img.convert("RGBA")
    if img.mode in ("RGBA", "LA"):
        # Quantize the RGB part; keep alpha as a separate mask.
        rgb = img.convert("RGB")
        pal = rgb.quantize(colors=colors, method=PIL.Image.Quantize.MEDIANCUT)
        # Re-attach alpha so transparency survives.
        pal = pal.convert("RGBA")
        pal.putalpha(img.getchannel("A"))
        return pal
    if img.mode != "RGB":
        img = img.convert("RGB")
    return img.quantize(colors=colors, method=PIL.Image.Quantize.MEDIANCUT)


def _save_multiframe(img: PIL.Image.Image, dst: Path, fmt: str, quality: int,
                     remove_metadata: bool, png_lossy: int) -> None:
    if fmt != img.format:
        raise ValueError("This output would lose frames or pages. Use Keep original.")
    if fmt == "PNG" and png_lossy:
        raise ValueError("Lossy PNG cannot preserve this animation. Use lossless PNG.")

    frame_count = img.n_frames
    options = {"save_all": True}
    if fmt in {"GIF", "WEBP", "AVIF", "PNG"}:
        if "loop" in img.info:
            options["loop"] = img.info["loop"]
        default_image = fmt == "PNG" and img.info.get("default_image", False)
        if default_image:
            options["default_image"] = True
        durations = []
        for index in range(int(bool(default_image)), frame_count):
            img.seek(index)
            img.load()
            durations.append(img.info.get("duration", 0))
        img.seek(0)
        if any(durations):
            options["duration"] = durations
    if fmt in {"WEBP", "AVIF", "HEIF"}:
        options["quality"] = quality
    if fmt == "PNG":
        if remove_metadata:
            options.update(icc_profile=None, exif=b"")
        else:
            options["pnginfo"] = _pnginfo_from(img)
    if fmt == "TIFF":
        options["compression"] = "raw"
    img.save(dst, fmt, **options)
    with PIL.Image.open(dst) as saved:
        if getattr(saved, "n_frames", 1) == frame_count:
            return
    dst.unlink()
    raise ValueError("The image encoder changed the frame or page count. Original preserved.")


def compress_image(src: Path, dst: Path, out_format: str, quality: int,
                   remove_metadata: bool = False, png_lossy: int = 0) -> None:
    """Compress ``src`` into ``dst``.

    - out_format: "keep" (use src extension), "png", "jpg", "webp"
    - quality: 1-100, only meaningful for JPEG/WEBP
    - remove_metadata: strip embedded metadata (PNG tEXt chunks etc.);
      when False, existing PNG tEXt is preserved
    - png_lossy: 0 = off (lossless PNG); 1-9 = quantize to a palette
      (lossy). Higher strength = fewer colors = smaller file.
    """
    if Path(src).suffix.lower() in {".heic", ".heif"} and register_heif_opener is None:
        raise RuntimeError("Install pillow-heif from requirements.txt to read HEIC or HEIF.")
    fmt = _target_format(Path(src), out_format)
    with PIL.Image.open(src) as img:
        if getattr(img, "n_frames", 1) > 1:
            _save_multiframe(img, dst, fmt, quality, remove_metadata, png_lossy)
        elif fmt == "JPEG":
            img = _to_rgb(img)
            img.save(dst, "JPEG", quality=quality, optimize=True)
        elif fmt == "PNG":
            if png_lossy and png_lossy > 0:
                img = _quantize_png(img, png_lossy)
                if remove_metadata:
                    img = _strip_metadata(img)
                img.save(dst, "PNG", optimize=True)
            else:
                if remove_metadata:
                    img = _strip_metadata(img)
                # Pillow does not carry tEXt chunks over automatically —
                # rebuild and pass them explicitly to preserve metadata.
                img.save(dst, "PNG", optimize=True,
                         pnginfo=_pnginfo_from(img))
        elif fmt == "WEBP":
            img.save(dst, "WEBP", quality=quality, method=4)
        elif fmt in {"AVIF", "HEIF"}:
            img.save(dst, fmt, quality=quality)
        else:
            img.save(dst)
