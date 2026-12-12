"""Integration scenarios for compress-and-replace with real dummy files.

Each scenario creates real media files (ffmpeg testsrc videos, Pillow
images), runs the full pipeline, and asserts the final on-disk state:
the compressed file exists and is valid, the old name is gone when the
name changed, backups exist, and no _tmp files are left behind.

Variant matrix:
  - exact-match extension   (clip.mp4 -> mp4)      the reported bug
  - case-only extension     (CLIP.MP4 -> mp4)      Windows same-file case
  - true conversion         (clip.mov -> mp4)      regression check
  - normal png -> jpg       (photo.png -> jpg)     user question: no bug
  - case-only image         (PHOTO.JPG -> jpg)     Windows same-file case
  - in-place keep           (photo.png -> keep)    regression check
  - case-only name template (CLIP.MP4 -> clip.mp4) custom naming
  - mixed parallel batch    (4 files at once)      concurrency smoke test
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import PIL.Image
import PIL.PngImagePlugin
import pytest

from src.models import FileItem, Settings
from src.pipeline import run_pipeline


# -- dummy file factories ----------------------------------------------------

def make_video(path: Path) -> None:
    """Create a real 1s 320x240 H.264 test video (no audio)."""
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=15",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(path),
    ], check=True)


def make_image(path: Path, fmt: str, alpha: bool = False) -> None:
    """Create a real 128x128 image with a compressible gradient pattern."""
    mode = "RGBA" if alpha else "RGB"
    data = []
    for x in range(128):
        for y in range(128):
            if alpha:
                data.append(((x * 7) % 256, (y * 11) % 256,
                             ((x + y) * 3) % 256, (x ^ y) % 256))
            else:
                data.append(((x * 7) % 256, (y * 11) % 256,
                             ((x + y) * 3) % 256))
    img = PIL.Image.new(mode, (128, 128))
    img.putdata(data)
    if fmt == "PNG":
        info = PIL.PngImagePlugin.PngInfo()
        info.add_text("comment", "dummy metadata")
        img.save(path, "PNG", pnginfo=info)
    elif fmt == "JPEG":
        img.save(path, "JPEG", quality=95)
    elif fmt == "WEBP":
        img.save(path, "WEBP", quality=95)
    else:
        raise ValueError(fmt)


# -- pipeline helpers ----------------------------------------------------------

def base_settings(**overrides) -> Settings:
    s = Settings(
        video_codec="libx264",  # CPU: deterministic, no GPU dependency
        container="keep",
        quality="balanced",
        mode="crf",
        skip_larger=False,  # force the replace path regardless of size
        backup=True,
        image_out="keep",
        image_quality=90,
        png_lossy=0,
        remove_metadata=True,
        video_workers=2,
        image_workers=2,
    )
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


def item_for(path: Path, kind: str) -> FileItem:
    return FileItem(path=path, kind=kind, size=path.stat().st_size)


def run_quiet(items: list[FileItem], settings: Settings):
    logs: list[str] = []
    result = run_pipeline(
        items, settings,
        progress_cb=lambda d, t: None,
        log_cb=logs.append,
        current_cb=None,
    )
    return result, logs


def assert_valid_video(path: Path) -> None:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=format_name",
         "-of", "csv=p=0", str(path)],
        capture_output=True,
    )
    assert r.returncode == 0, f"ffprobe failed for {path}: {r.stderr.decode()}"


def assert_valid_image(path: Path, fmt: str) -> None:
    with PIL.Image.open(path) as img:
        img.load()
        assert img.format == fmt, f"{path}: format {img.format} != {fmt}"


def assert_no_tmp_leftovers(directory: Path) -> None:
    leftovers = [p.name for p in directory.iterdir()
                 if Path(p.name).stem.endswith("_tmp")]
    assert not leftovers, f"tmp leftovers: {leftovers}"


# -- scenarios -----------------------------------------------------------------

def test_video_exact_match_ext(tmp_path):
    """S1: clip.mp4 + container mp4 (exact match). The reported bug: the
    compressed file must survive, not be deleted."""
    src = tmp_path / "clip.mp4"
    make_video(src)
    items = [item_for(src, "video")]

    result, logs = run_quiet(items, base_settings(container="mp4"))

    assert result["success"] == 1 and result["failed"] == 0
    assert src.exists(), "compressed file was deleted (the bug)"
    assert_valid_video(src)
    assert (tmp_path / "__backup__" / "clip.mp4").exists()
    assert_no_tmp_leftovers(tmp_path)
    assert items[0].path == src
    assert any(l.startswith("OK: clip.mp4") for l in logs)


def test_video_case_only_ext_true_rename(tmp_path):
    """S2: CLIP.MP4 + container mp4. On a case-sensitive FS this is a true
    rename to CLIP.mp4; on Windows it takes the same-file branch (case-only
    rename to the same name). Either way the compressed file must survive."""
    src = tmp_path / "CLIP.MP4"
    make_video(src)
    items = [item_for(src, "video")]

    result, logs = run_quiet(items, base_settings(container="mp4"))

    assert result["success"] == 1 and result["failed"] == 0
    final = tmp_path / "CLIP.mp4"
    assert final.exists(), "compressed file was deleted (the bug)"
    assert_valid_video(final)
    assert {p.name for p in tmp_path.iterdir() if p.is_file()} == {"CLIP.mp4"}
    assert {p.name for p in (tmp_path / "__backup__").iterdir()} == {"CLIP.MP4"}
    assert_no_tmp_leftovers(tmp_path)
    assert items[0].path == final
    assert any(l.startswith("OK: CLIP.mp4") for l in logs)


def test_video_true_conversion(tmp_path):
    """S3: clip.mov + container mp4 (real extension change). Regression:
    this path worked before and must keep working."""
    src = tmp_path / "clip.mov"
    make_video(src)
    items = [item_for(src, "video")]

    result, logs = run_quiet(items, base_settings(container="mp4"))

    assert result["success"] == 1 and result["failed"] == 0
    final = tmp_path / "clip.mp4"
    assert final.exists()
    assert_valid_video(final)
    assert not src.exists()
    assert (tmp_path / "__backup__" / "clip.mov").exists()
    assert_no_tmp_leftovers(tmp_path)


def test_video_uppercase_source_conversion(tmp_path):
    """S11: clip.MKV + container mp4 (uppercase source, true conversion)."""
    src = tmp_path / "clip.MKV"
    make_video(src)
    items = [item_for(src, "video")]

    result, _ = run_quiet(items, base_settings(container="mp4"))

    assert result["success"] == 1 and result["failed"] == 0
    final = tmp_path / "clip.mp4"
    assert final.exists()
    assert_valid_video(final)
    assert not src.exists()
    assert_no_tmp_leftovers(tmp_path)


def test_video_keep_inplace(tmp_path):
    """S8: clip.mp4 + container keep (in-place). Regression check."""
    src = tmp_path / "clip.mp4"
    make_video(src)
    items = [item_for(src, "video")]

    result, _ = run_quiet(items, base_settings(container="keep"))

    assert result["success"] == 1 and result["failed"] == 0
    assert src.exists()
    assert_valid_video(src)
    assert (tmp_path / "__backup__" / "clip.mp4").exists()
    assert_no_tmp_leftovers(tmp_path)


def test_image_png_to_jpg(tmp_path):
    """S4: photo.png + image_out jpg. User question: normal png->jpg is a
    real extension change and must work (no deletion bug)."""
    src = tmp_path / "photo.png"
    make_image(src, "PNG", alpha=True)  # RGBA: also exercises alpha flatten
    items = [item_for(src, "image")]

    result, logs = run_quiet(items, base_settings(image_out="jpg"))

    assert result["success"] == 1 and result["failed"] == 0
    final = tmp_path / "photo.jpg"
    assert final.exists(), "compressed file was deleted"
    assert_valid_image(final, "JPEG")
    assert not src.exists()
    assert (tmp_path / "__backup__" / "photo.png").exists()
    assert_no_tmp_leftovers(tmp_path)
    assert items[0].path == final
    assert any(l.startswith("OK: photo.jpg") for l in logs)


def test_image_case_only_jpg(tmp_path):
    """S5: PHOTO.JPG + image_out jpg (case-only). The reported bug for
    images: the compressed file must survive."""
    src = tmp_path / "PHOTO.JPG"
    make_image(src, "JPEG")
    items = [item_for(src, "image")]

    result, logs = run_quiet(items, base_settings(image_out="jpg"))

    assert result["success"] == 1 and result["failed"] == 0
    final = tmp_path / "PHOTO.jpg"
    assert final.exists(), "compressed file was deleted (the bug)"
    assert_valid_image(final, "JPEG")
    assert {p.name for p in tmp_path.iterdir() if p.is_file()} == {"PHOTO.jpg"}
    assert (tmp_path / "__backup__" / "PHOTO.JPG").exists()
    assert_no_tmp_leftovers(tmp_path)
    assert items[0].path == final


def test_image_case_only_png(tmp_path):
    """S6: PHOTO.PNG + image_out png (case-only)."""
    src = tmp_path / "PHOTO.PNG"
    make_image(src, "PNG")
    items = [item_for(src, "image")]

    result, _ = run_quiet(items, base_settings(image_out="png"))

    assert result["success"] == 1 and result["failed"] == 0
    final = tmp_path / "PHOTO.png"
    assert final.exists(), "compressed file was deleted (the bug)"
    assert_valid_image(final, "PNG")
    assert {p.name for p in tmp_path.iterdir() if p.is_file()} == {"PHOTO.png"}
    assert_no_tmp_leftovers(tmp_path)


def test_image_keep_inplace(tmp_path):
    """S7: photo.png + image_out keep (in-place). Regression check."""
    src = tmp_path / "photo.png"
    make_image(src, "PNG")
    items = [item_for(src, "image")]

    result, _ = run_quiet(items, base_settings(image_out="keep"))

    assert result["success"] == 1 and result["failed"] == 0
    assert src.exists()
    assert_valid_image(src, "PNG")
    assert (tmp_path / "__backup__" / "photo.png").exists()
    assert_no_tmp_leftovers(tmp_path)


def test_image_webp_to_jpg(tmp_path):
    """S12: photo.webp + image_out jpg (different source format)."""
    src = tmp_path / "photo.webp"
    make_image(src, "WEBP")
    items = [item_for(src, "image")]

    result, _ = run_quiet(items, base_settings(image_out="jpg"))

    assert result["success"] == 1 and result["failed"] == 0
    final = tmp_path / "photo.jpg"
    assert final.exists()
    assert_valid_image(final, "JPEG")
    assert not src.exists()
    assert_no_tmp_leftovers(tmp_path)


def test_video_case_only_template(tmp_path):
    """S9: Apply a template that changes only the filename's case."""
    src = tmp_path / "CLIP.MP4"
    make_video(src)
    items = [item_for(src, "video")]

    result, logs = run_quiet(items, base_settings(output_template="clip.mp4"))

    assert result["success"] == 1 and result["failed"] == 0
    final = tmp_path / "clip.mp4"
    assert final.exists(), "compressed file was deleted (the bug)"
    assert_valid_video(final)
    assert {p.name for p in tmp_path.iterdir() if p.is_file()} == {"clip.mp4"}
    assert (tmp_path / "__backup__" / "CLIP.MP4").exists()
    assert_no_tmp_leftovers(tmp_path)
    assert items[0].path == final
    assert any(l.startswith("OK: clip.mp4") for l in logs)


def test_output_template_real_files(tmp_path):
    """S13: output_template renames the real compressed outputs."""
    v = tmp_path / "clip.mp4"
    make_video(v)
    img = tmp_path / "photo.png"
    make_image(img, "PNG")
    items = [item_for(v, "video"), item_for(img, "image")]

    result, logs = run_quiet(items, base_settings(
        container="mp4", image_out="jpg",
        output_template="{stem}_small.{ext}"))

    assert result["success"] == 2 and result["failed"] == 0
    assert (tmp_path / "clip_small.mp4").exists()
    assert_valid_video(tmp_path / "clip_small.mp4")
    assert (tmp_path / "photo_small.jpg").exists()
    assert_valid_image(tmp_path / "photo_small.jpg", "JPEG")
    assert not v.exists() and not img.exists()
    assert items[0].path == tmp_path / "clip_small.mp4"
    assert items[1].path == tmp_path / "photo_small.jpg"
    assert_no_tmp_leftovers(tmp_path)
    assert any(l.startswith("OK: clip_small.mp4") for l in logs)


def test_mixed_parallel_batch(tmp_path):
    """S10: 4 files at once (2 videos, 2 images), mixed case variants.
    Concurrency smoke test: every file must end up correct."""
    v1 = tmp_path / "clip.mp4"      # exact match
    v2 = tmp_path / "CLIP2.MP4"     # case-only
    i1 = tmp_path / "photo.png"     # png -> jpg
    i2 = tmp_path / "PHOTO2.JPG"    # case-only
    make_video(v1)
    make_video(v2)
    make_image(i1, "PNG")
    make_image(i2, "JPEG")
    items = [item_for(v1, "video"), item_for(v2, "video"),
             item_for(i1, "image"), item_for(i2, "image")]

    result, logs = run_quiet(
        items, base_settings(container="mp4", image_out="jpg"))

    assert result["success"] == 4 and result["failed"] == 0
    assert v1.exists() and v1.name == "clip.mp4"
    assert_valid_video(v1)
    assert (tmp_path / "CLIP2.mp4").exists()
    assert_valid_video(tmp_path / "CLIP2.mp4")
    assert (tmp_path / "photo.jpg").exists()
    assert_valid_image(tmp_path / "photo.jpg", "JPEG")
    assert not i1.exists()
    assert (tmp_path / "PHOTO2.jpg").exists()
    assert_valid_image(tmp_path / "PHOTO2.jpg", "JPEG")
    assert {p.name for p in tmp_path.iterdir() if p.is_file()} == {
        "clip.mp4", "CLIP2.mp4", "photo.jpg", "PHOTO2.jpg",
    }
    assert_no_tmp_leftovers(tmp_path)
    # item.path updated to the files that now exist
    assert items[0].path == v1
    assert items[1].path == tmp_path / "CLIP2.mp4"
    assert items[2].path == tmp_path / "photo.jpg"
    assert items[3].path == tmp_path / "PHOTO2.jpg"
