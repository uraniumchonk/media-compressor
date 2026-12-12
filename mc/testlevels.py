"""Quality-level comparison runs ("Test levels") — v1 test_worker parity.

Compress ONE file at a spread of quality levels so the user can compare
size vs. quality before committing to a setting. Outputs land in
``__test_output__/`` next to the source (the scanner excludes that
folder, so test output is never re-processed as media).

v2 changes vs v1 test_worker: typed :class:`LevelResult` list instead of
log-only (GUI/CLI can render a table), tool/probe failures raise instead
of being logged-and-forgotten, and v1's unused ``strength`` parameter is
dropped (the lossy-PNG set was always fixed at 1/3/5/7/9).
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from .errors import McError, ToolNotFound
from .images import compress_image
from .models import MediaKind, VideoCodec
from .plans import build_video_cmd
from .probe import find_ffmpeg, probe
from .safety import TEST_OUTPUT_DIR
from .util import fmt_size, pct_delta, sanitize_label

# Video test levels: (label, mode, crf, target_bitrate_k)
VIDEO_LEVELS: tuple[tuple[str, str, int, int | None], ...] = (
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
)

# Image test levels: (label, quality)
IMAGE_LEVELS: tuple[tuple[str, int], ...] = (
    ("Q30", 30),
    ("Q50", 50),
    ("Q65", 65),
    ("Q80", 80),
    ("Q85", 85),
    ("Q90", 90),
    ("Q95", 95),
    ("Q100", 100),
)

# Lossy-PNG strengths compared for PNG sources (v1 parity).
PNG_LOSSY_LEVELS = (1, 3, 5, 7, 9)

_LEVEL_TIMEOUT = 120  # seconds per level (v1 parity)


@dataclass(frozen=True)
class LevelResult:
    """One level's outcome (``size`` None = the level failed)."""

    label: str
    size: int | None = None
    error: str = ""
    path: Path | None = None

    @property
    def ok(self) -> bool:
        return self.size is not None


def make_test_output_dir(src: Path) -> Path:
    """``__test_output__/`` next to the source, created on demand.

    (Named ``make_*`` on purpose: a public ``test_*`` name gets collected
    as a test case by pytest whenever a test module imports it.)
    """
    out = Path(src).parent / TEST_OUTPUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    return out


def run_video_levels(src: Path, output_dir: Path,
                     codec: str | VideoCodec,
                     log_cb=None) -> list[LevelResult]:
    """Compress ``src`` at every :data:`VIDEO_LEVELS` entry into ``output_dir``.

    v1 parity: MP4 container, deinterlace from probe, 120 s per level,
    per-level failures logged while the run continues. Returns the typed
    results. Raises :class:`ToolNotFound` / :class:`ProbeError` up front
    (v1 only logged those and returned silently).
    """
    log = log_cb or (lambda _msg: None)
    ffmpeg_path = find_ffmpeg()
    if ffmpeg_path is None:
        raise ToolNotFound("ffmpeg not found")
    info = probe(src)
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    orig_size = Path(src).stat().st_size
    log(f"Original: {Path(src).name} = {fmt_size(orig_size)}")
    log(f"Codec: {codec}")
    log("-" * 50)

    results: list[LevelResult] = []
    for label, mode, crf, bitrate_k in VIDEO_LEVELS:
        out = Path(output_dir) / f"test_{sanitize_label(label)}.mp4"
        try:
            argv = build_video_cmd(
                src, out, codec, "mp4", crf, info.audio_codec,
                mode=mode, target_bitrate_k=bitrate_k,
                deinterlace=info.interlaced,
            )
            argv[0] = ffmpeg_path
            proc = subprocess.run(argv, capture_output=True,
                                  timeout=_LEVEL_TIMEOUT)
            if proc.returncode != 0:
                err = proc.stderr.decode("utf-8", errors="replace")
                error = f"FAILED ({err[-100:]})"
                log(f"  {label}: {error}")
                results.append(LevelResult(label, error=error))
                continue
            new_size = out.stat().st_size
            log(f"  {label:<22} {fmt_size(new_size):>10}  "
                f"({pct_delta(orig_size, new_size)})")
            results.append(LevelResult(label, size=new_size, path=out))
        except subprocess.TimeoutExpired:
            log(f"  {label}: TIMEOUT")
            results.append(LevelResult(label, error="TIMEOUT"))
        except Exception as e:  # per-level failure must not stop the run
            log(f"  {label}: ERROR ({e})")
            results.append(LevelResult(label, error=str(e)))

    log("-" * 50)
    log(f"Output dir: {output_dir}")
    return results


def run_image_levels(src: Path, output_dir: Path,
                     log_cb=None) -> list[LevelResult]:
    """Compress ``src`` at every :data:`IMAGE_LEVELS` quality (JPEG).

    PNG sources additionally get the lossless + lossy-PNG comparison
    (v1 parity: raw-byte log lines for that section).
    """
    log = log_cb or (lambda _msg: None)
    src = Path(src)
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    orig_size = src.stat().st_size
    log(f"Original: {src.name} = {fmt_size(orig_size)}")
    log("-" * 50)

    results: list[LevelResult] = []
    for label, quality in IMAGE_LEVELS:
        out = Path(output_dir) / f"test_{label}.jpg"
        try:
            compress_image(src, out, "jpg", quality)
            new_size = out.stat().st_size
            log(f"  {label:<22} {fmt_size(new_size):>10}  "
                f"({pct_delta(orig_size, new_size)})")
            results.append(LevelResult(label, size=new_size, path=out))
        except Exception as e:
            log(f"  {label}: ERROR ({e})")
            results.append(LevelResult(label, error=str(e)))

    # Lossy PNG (quantized) — only meaningful for PNG sources.
    if src.suffix.lower() == ".png":
        log("-" * 50)
        log("PNG 壓縮比較 (0=無損 / 1-9=有損):")
        base = Path(output_dir) / "test_png_lossless.png"
        try:
            compress_image(src, base, "png", 90, png_lossy=0)
            new_size = base.stat().st_size
            log(f"  0 (無損)        {new_size:>10} B  "
                f"({pct_delta(orig_size, new_size)})")
            results.append(LevelResult("0 (無損)", size=new_size, path=base))
        except Exception as e:
            log(f"  0 (無損): ERROR ({e})")
            results.append(LevelResult("0 (無損)", error=str(e)))
        for strength in PNG_LOSSY_LEVELS:
            out = Path(output_dir) / f"test_png_lossy_s{strength}.png"
            try:
                compress_image(src, out, "png", 90, png_lossy=strength)
                new_size = out.stat().st_size
                log(f"  {strength} (有損)         {new_size:>10} B  "
                    f"({pct_delta(orig_size, new_size)})")
                results.append(LevelResult(f"{strength} (有損)",
                                           size=new_size, path=out))
            except Exception as e:
                log(f"  {strength} (有損): ERROR ({e})")
                results.append(LevelResult(f"{strength} (有損)",
                                           error=str(e)))

    log("-" * 50)
    log(f"Output dir: {output_dir}")
    return results


def run_levels(src: Path, kind: MediaKind | str,
               output_dir: Path | None = None,
               codec: str | VideoCodec = VideoCodec.H264_NVENC,
               log_cb=None) -> list[LevelResult]:
    """Dispatch by media kind (GUI/CLI entry point)."""
    kind = MediaKind(kind)
    src = Path(src)
    out = (Path(output_dir) if output_dir is not None
           else make_test_output_dir(src))
    out.mkdir(parents=True, exist_ok=True)
    if kind is MediaKind.VIDEO:
        return run_video_levels(src, out, codec, log_cb)
    if kind is MediaKind.IMAGE:
        return run_image_levels(src, out, log_cb)
    raise McError(f"not a media file: {src}")
