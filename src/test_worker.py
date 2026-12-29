"""Test worker: compress a single file at multiple quality levels for comparison."""
from __future__ import annotations

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from src.ffmpeg_util import build_video_cmd, find_ffmpeg, probe
from src.image_worker import compress_image
from src.models import Settings

_VIDEO_SAMPLE_SECONDS = 60

# Video test levels: (label, mode, crf, target_bitrate_k)
VIDEO_LEVELS = [
    ("CRF 18 (high)", "crf", 18, None),
    ("CRF 20", "crf", 20, None),
    ("CRF 23 (balanced)", "crf", 23, None),
    ("CRF 25", "crf", 25, None),
    ("CRF 28", "crf", 28, None),
    ("CRF 30", "crf", 30, None),
    ("CRF 32", "crf", 32, None),
    ("CRF 35 (smallest)", "crf", 35, None),
    ("4 Mbps", "bitrate", 0, 4000),
    ("8 Mbps", "bitrate", 0, 8000),
    ("12 Mbps", "bitrate", 0, 12000),
    ("16 Mbps", "bitrate", 0, 16000),
]

# Image test levels: (label, quality)
IMAGE_LEVELS = [
    ("Q30", 30),
    ("Q50", 50),
    ("Q65", 65),
    ("Q80", 80),
    ("Q85", 85),
    ("Q90", 90),
    ("Q95", 95),
    ("Q100", 100),
]


def _fmt_size(nbytes: int) -> str:
    if nbytes < 1024:
        return f"{nbytes} B"
    elif nbytes < 1024 ** 2:
        return f"{nbytes / 1024:.1f} KB"
    elif nbytes < 1024 ** 3:
        return f"{nbytes / 1024 ** 2:.1f} MB"
    else:
        return f"{nbytes / 1024 ** 3:.2f} GB"


def test_video(src: Path, output_dir: Path, settings: Settings, log_cb) -> None:
    """Compare quality levels using the same bounded sample of the source."""
    ffmpeg_path = find_ffmpeg()
    if ffmpeg_path is None:
        log_cb("ERROR: ffmpeg not found")
        return
    try:
        source = probe(src)
    except (OSError, RuntimeError, ValueError) as exc:
        log_cb(f"ERROR: {exc}")
        return

    try:
        duration = float(source.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    if not math.isfinite(duration) or duration < 0:
        duration = 0
    sample_seconds = min(duration, _VIDEO_SAMPLE_SECONDS) if duration else _VIDEO_SAMPLE_SECONDS
    start = max(0, (duration - sample_seconds) / 2)
    levels = VIDEO_LEVELS.copy()
    if settings.custom_crf_enabled and not any(
        mode == "crf" and crf == settings.custom_crf for _, mode, crf, _ in levels
    ):
        levels.insert(0, (f"CRF {settings.custom_crf} (custom)", "crf", settings.custom_crf, None))
    log_cb(f"Original: {src.name} = {_fmt_size(src.stat().st_size)}")
    log_cb(f"Codec: {settings.video_codec} | Sample: {start:.2f}s to {start + sample_seconds:.2f}s")
    log_cb("-" * 50)

    with TemporaryDirectory(dir=output_dir) as staging:
        temp_clip = Path(staging) / "sample.mp4"
        for label, mode, crf, bitrate_k in levels:
            out = output_dir / f"test_{label.replace(' ', '_').replace('(', '').replace(')', '')}.mp4"
            try:
                cmd = build_video_cmd(
                    src, temp_clip, settings.video_codec, "mp4", crf, source["audio_codec"],
                    mode=mode, target_bitrate_k=bitrate_k, preset=settings.encoder_preset,
                    max_height=settings.max_height, audio_bitrate=settings.audio_bitrate,
                    deinterlace=source["interlaced"],
                )
                cmd[:1] = [ffmpeg_path, "-nostdin", "-loglevel", "error", "-ss", f"{start:.6f}"]
                cmd[-1:-1] = ["-t", f"{sample_seconds:.6f}"]
                result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
                if result.returncode != 0:
                    err = result.stderr.decode("utf-8", errors="replace").strip()
                    log_cb(f"  {label}: FAILED ({err[:1000] or result.returncode})")
                    continue
                new_size = temp_clip.stat().st_size
                temp_clip.replace(out)
                estimate = f" | Full video estimate: {_fmt_size(round(new_size * duration / sample_seconds))}" if duration else ""
                log_cb(f"  {label:<22} Sample: {_fmt_size(new_size)}{estimate}")
            except subprocess.TimeoutExpired:
                log_cb(f"  {label}: TIMEOUT")
            except (OSError, ValueError) as exc:
                log_cb(f"  {label}: ERROR ({exc})")
            finally:
                temp_clip.unlink(missing_ok=True)

    log_cb("-" * 50)
    log_cb(f"Output dir: {output_dir}")


def test_image(src: Path, output_dir: Path, strength: int, log_cb) -> None:
    """Compress an image at multiple quality levels; log sizes.

    JPEG levels are always shown. If the source is a PNG, also test the
    lossy PNG (quantized) compression at the requested strength.
    """
    orig_size = src.stat().st_size
    log_cb(f"Original: {src.name} = {_fmt_size(orig_size)}")
    log_cb("-" * 50)

    for label, quality in IMAGE_LEVELS:
        out = output_dir / f"test_{label}.jpg"
        try:
            compress_image(src, out, "jpg", quality)
            new_size = out.stat().st_size
            delta = new_size - orig_size
            pct = (delta / orig_size * 100) if orig_size else 0
            sign = "+" if delta > 0 else ""
            log_cb(f"  {label:<22} {_fmt_size(new_size):>10}  ({sign}{pct:.1f}%)")
        except Exception as e:
            log_cb(f"  {label}: ERROR ({e})")

    # Lossy PNG (quantized) — only meaningful for PNG sources.
    # Test a range of strengths so the user can compare size vs quality.
    if src.suffix.lower() == ".png":
        log_cb("-" * 50)
        log_cb("PNG 壓縮比較 (0=無損 / 1-9=有損):")
        # 先測無損基準
        base = output_dir / "test_png_lossless.png"
        try:
            compress_image(src, base, "png", 90, png_lossy=0)
            new_size = base.stat().st_size
            delta = new_size - orig_size
            pct = (delta / orig_size * 100) if orig_size else 0
            sign = "+" if delta > 0 else ""
            log_cb(f"  0 (無損)        {new_size:>10} B  ({sign}{pct:.1f}%)")
        except Exception as e:
            log_cb(f"  0 (無損): ERROR ({e})")
        # 再測各強度有損
        for s in (1, 3, 5, 7, 9):
            out = output_dir / f"test_png_lossy_s{s}.png"
            try:
                compress_image(src, out, "png", 90, png_lossy=s)
                new_size = out.stat().st_size
                delta = new_size - orig_size
                pct = (delta / orig_size * 100) if orig_size else 0
                sign = "+" if delta > 0 else ""
                log_cb(f"  {s} (有損)         {new_size:>10} B  ({sign}{pct:.1f}%)")
            except Exception as e:
                log_cb(f"  {s} (有損): ERROR ({e})")

    log_cb("-" * 50)
    log_cb(f"Output dir: {output_dir}")
