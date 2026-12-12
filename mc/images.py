"""Image compression via Pillow (v1 parity, typed errors).

Contracts carried over from v1:

- JPEG output flattens transparency onto white (P -> RGBA -> paste);
- lossless PNG keeps tEXt chunks unless ``remove_metadata`` (rebuild via
  PngInfo — Pillow does not carry them over automatically);
- metadata stripping uses copy() + cleared info, NEVER frombytes/tobytes
  (that loses the palette on P-mode images and produces all-black output);
- lossy PNG quantizes to a palette (strength 1-9 -> 256-16 colors),
  keeping alpha;
- multi-frame images are only written back in their OWN format, losslessly:
  a format change or lossy PNG would drop frames/pages, so it raises;
  after saving, the written file is reopened and its frame count verified
  (mismatch -> delete the output and raise, original preserved).
"""
from __future__ import annotations

from pathlib import Path

import PIL.Image

from .errors import ImageFormatError, ToolNotFound
from .models import PNG_LOSSY_COLORS, SUFFIX_TO_PIL_FORMAT

try:
    from pillow_heif import register_heif_opener
except ImportError:
    register_heif_opener = None
else:
    register_heif_opener()


def _target_format(src: Path, out_format: str) -> str:
    if out_format == "png":
        return "PNG"
    if out_format == "jpg":
        return "JPEG"
    if out_format == "webp":
        return "WEBP"
    if out_format == "keep":
        fmt = SUFFIX_TO_PIL_FORMAT.get(src.suffix.lower())
        if fmt is None:
            raise ImageFormatError(f"unsupported source format: {src.suffix!r}")
        return fmt
    raise ImageFormatError(f"unsupported out_format: {out_format!r}")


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


def _quantize_png(img: PIL.Image.Image, strength: int) -> PIL.Image.Image:
    """Reduce a PNG to a palette (lossy) using PIL's quantizer.

    Handles alpha by quantizing RGB onto a white background and keeping the
    alpha channel, or simply quantizing the RGB image. Returns a "P" (palette)
    mode image which compresses much smaller than full-color RGB PNG.
    """
    colors = PNG_LOSSY_COLORS.get(strength, 64)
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
    """Write a multi-frame image, refusing anything that would lose frames."""
    if fmt != img.format:
        raise ImageFormatError(
            "This output would lose frames or pages. Use Keep original.")
    if fmt == "PNG" and png_lossy:
        raise ImageFormatError(
            "Lossy PNG cannot preserve this animation. Use lossless PNG.")

    frame_count = img.n_frames
    options: dict = {"save_all": True}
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
    # Verify the encoder actually kept every frame; a silent frame drop
    # must delete the output, never replace the original with a shorter
    # animation.
    with PIL.Image.open(dst) as saved:
        if getattr(saved, "n_frames", 1) == frame_count:
            return
    dst.unlink()
    raise ImageFormatError(
        "The image encoder changed the frame or page count. "
        "Original preserved.")


def compress_image(src: Path, dst: Path, out_format: str, quality: int,
                   remove_metadata: bool = False, png_lossy: int = 0) -> None:
    """Compress ``src`` into ``dst``.

    - out_format: "keep" (use src extension), "png", "jpg", "webp"
    - quality: 1-100, only meaningful for JPEG/WEBP
    - remove_metadata: strip embedded metadata (PNG tEXt chunks etc.);
      when False, existing PNG tEXt is preserved
    - png_lossy: 0 = off (lossless PNG); 1-9 = quantize to a palette
      (lossy). Higher strength = fewer colors = smaller file.

    Raises :class:`ImageFormatError` (also a ValueError) for unsupported
    formats and frame-losing conversions, :class:`ToolNotFound` when a
    HEIC/HEIF source is given without pillow-heif installed.
    """
    if Path(src).suffix.lower() in {".heic", ".heif"} and register_heif_opener is None:
        raise ToolNotFound(
            "Install pillow-heif from requirements.txt to read HEIC or HEIF.")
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
