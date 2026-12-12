"""Typed models, enums and constants for Media Compressor v2.

Design rules
------------
- Every magic string from v1 becomes an enum member whose value is exactly
  the old string, so config files, logs and ffmpeg argv stay comparable
  across versions.
- Enum members stringify to their value on every supported Python (3.10+)
  via :class:`_StrEnum`; never rely on ``repr()``.
- :class:`Settings` validates ranges at construction (v1 relied on GUI
  spinbox clamping, which left the CLI and config files unprotected) and
  serializes to plain JSON-safe dicts.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Any


class _StrEnum(str, Enum):
    """str-mixin enum that stringifies to its value on all Pythons."""

    def __str__(self) -> str:
        return self.value

    def __format__(self, spec: str) -> str:
        return format(self.value, spec)


# ---------------------------------------------------------------------------
# enums (values are the v1 magic strings, verbatim)
# ---------------------------------------------------------------------------

class MediaKind(_StrEnum):
    VIDEO = "video"
    IMAGE = "image"
    UNKNOWN = "unknown"


class ItemStatus(_StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


FINISHED_STATUSES = frozenset({
    ItemStatus.DONE, ItemStatus.FAILED,
    ItemStatus.SKIPPED, ItemStatus.CANCELLED,
})


class VideoCodec(_StrEnum):
    H264_NVENC = "h264_nvenc"
    HEVC_NVENC = "hevc_nvenc"
    AV1_NVENC = "av1_nvenc"
    LIBX264 = "libx264"
    LIBX265 = "libx265"
    LIBSVTAV1 = "libsvtav1"

    @property
    def is_nvenc(self) -> bool:
        return self.value.endswith("_nvenc")

    @property
    def family(self) -> str:
        """Quality-preset table key: h264 / hevc / av1."""
        return self.value.removesuffix("_nvenc")


class Container(_StrEnum):
    KEEP = "keep"
    MP4 = "mp4"
    MOV = "mov"
    MKV = "mkv"


class QualityPreset(_StrEnum):
    HIGH = "high"
    BALANCED = "balanced"
    SMALLEST = "smallest"


class RateMode(_StrEnum):
    CRF = "crf"
    BITRATE = "bitrate"
    PERCENT = "percent"


class ImageOutput(_StrEnum):
    KEEP = "keep"
    PNG = "png"
    JPG = "jpg"
    WEBP = "webp"


# ---------------------------------------------------------------------------
# constant tables (parity with v1)
# ---------------------------------------------------------------------------

VIDEO_EXTS = frozenset({
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv",
    ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts", ".mts", ".3gp",
})

IMAGE_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff",
    ".gif", ".avif", ".heic", ".heif",
})

# Video CRF presets (NVENC uses -cq, CPU encoders use -crf).
QUALITY_PRESETS: dict[QualityPreset, dict[str, int]] = {
    QualityPreset.HIGH: {"h264": 18, "hevc": 20, "av1": 25},
    QualityPreset.BALANCED: {"h264": 23, "hevc": 24, "av1": 30},
    QualityPreset.SMALLEST: {"h264": 28, "hevc": 28, "av1": 35},
}

# Fallback CRF for CPU encoders missing from QUALITY_PRESETS.
DEFAULT_CRF: dict[str, int] = {"libx264": 23, "libx265": 24, "libsvtav1": 30}

# Audio codecs each target container can carry without re-encoding.
SUPPORTED_AUDIO: dict[str, frozenset[str]] = {
    "mp4": frozenset({"aac", "ac3", "mp3", "alac"}),
    "mov": frozenset({"aac", "ac3", "mp3", "alac"}),
    "mkv": frozenset({"aac", "ac3", "opus", "vorbis", "flac", "mp3"}),
    "m2ts": frozenset({"ac3"}),
}

MP4_SUBTITLE_CODECS = frozenset({"mov_text", "subrip", "text"})

# Subtitle codecs each container can carry (mkv carries anything).
SUBTITLE_CONTAINER_SUPPORT: dict[str, frozenset[str]] = {
    "mp4": MP4_SUBTITLE_CODECS,
    "mov": MP4_SUBTITLE_CODECS,
    "webm": frozenset({"webvtt"}),
    "mts": frozenset({"hdmv_pgs_subtitle"}),
    "m2ts": frozenset({"hdmv_pgs_subtitle"}),
}

AVCHD_CONTAINERS = frozenset({"mts", "m2ts"})

# AC-3 only accepts these bitrates (kbps); m2ts audio snaps to the nearest.
AC3_VALID_BITRATES = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160,
                      192, 224, 256, 320, 384, 448, 512)

# PNG lossy strength -> palette size (fewer colors = more compression).
PNG_LOSSY_COLORS = {1: 256, 2: 192, 3: 128, 4: 96, 5: 64,
                    6: 48, 7: 32, 8: 24, 9: 16}

SUFFIX_TO_PIL_FORMAT = {
    ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP",
    ".bmp": "BMP", ".gif": "GIF", ".tiff": "TIFF", ".tif": "TIFF",
    ".avif": "AVIF", ".heic": "HEIF", ".heif": "HEIF",
}

X264_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast",
                "medium", "slower", "slow", "veryslow")

NVENC_RATE_PRESET = "p4"  # fixed NVENC preset (parity with v1)


# ---------------------------------------------------------------------------
# dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MediaInfo:
    """Result of probing one video file (typed replacement for v1's dict)."""

    video_codec: str | None = None
    audio_codec: str | None = None
    video_bitrate_bps: int | None = None
    interlaced: bool = False
    subtitle_codecs: tuple[str, ...] = ()
    width: int | None = None
    height: int | None = None


@dataclass
class MediaItem:
    """One file to process.

    ``path`` is the source and never mutated; ``out_path`` records where
    the result landed (v1 mutated ``path`` in place, which made
    verification depend on an implicit contract). ``error`` carries the
    failure reason for GUI/CLI display.
    """

    path: Path
    kind: MediaKind
    size: int
    status: ItemStatus = ItemStatus.PENDING
    out_path: Path | None = None
    error: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", MediaKind(self.kind))
        object.__setattr__(self, "status", ItemStatus(self.status))

    @property
    def final_path(self) -> Path:
        """Where this item's file lives now (result after replace, else source)."""
        return self.out_path if self.out_path is not None else self.path


@dataclass(frozen=True)
class Settings:
    """All compression options, validated at construction.

    Field names, defaults and semantics are v1-compatible; values are
    enums that also accept (and coerce) the v1 strings.
    """

    video_codec: VideoCodec = VideoCodec.H264_NVENC
    container: Container = Container.KEEP
    quality: QualityPreset = QualityPreset.BALANCED
    mode: RateMode = RateMode.CRF
    target_bitrate: int = 8          # Mbps (bitrate mode)
    target_percent: int = 50         # % of original (percent mode)
    custom_crf_enabled: bool = False
    custom_crf: int = 23
    encoder_preset: str = "medium"   # x264/x265 speed preset (CPU codecs)
    audio_bitrate: int = 192         # kbps when audio must be re-encoded
    max_height: int = 0              # 0 = no limit; else scale down to it
    image_out: ImageOutput = ImageOutput.KEEP
    image_quality: int = 95
    png_lossy: int = 0               # 0 = lossless; 1-9 = quantize
    output_template: str = ""        # e.g. "{stem}_compressed.{ext}"
    video_workers: int = 3
    image_workers: int = 16
    backup: bool = False
    recursive: bool = True
    skip_larger: bool = True         # result not smaller -> skip replace
    remove_metadata: bool = False
    include_video: bool = True       # load-time filters
    include_image: bool = True
    ext_filter: str = ""             # comma-separated, e.g. ".png,.jpg"

    def __post_init__(self) -> None:
        object.__setattr__(self, "video_codec", VideoCodec(self.video_codec))
        object.__setattr__(self, "container", Container(self.container))
        object.__setattr__(self, "quality", QualityPreset(self.quality))
        object.__setattr__(self, "mode", RateMode(self.mode))
        object.__setattr__(self, "image_out", ImageOutput(self.image_out))

        _range("target_bitrate", self.target_bitrate, 1, 100)
        _range("target_percent", self.target_percent, 5, 100)
        _range("custom_crf", self.custom_crf, 0, 63)
        _range("audio_bitrate", self.audio_bitrate, 32, 512)
        _range("max_height", self.max_height, 0, 2160)
        _range("image_quality", self.image_quality, 1, 100)
        _range("png_lossy", self.png_lossy, 0, 9)
        _range("video_workers", self.video_workers, 1, 8)
        _range("image_workers", self.image_workers, 1, 32)

        if self.encoder_preset not in X264_PRESETS:
            raise ValueError(
                f"encoder_preset must be one of {X264_PRESETS}, "
                f"got {self.encoder_preset!r}")
        if self.output_template:
            try:
                self.output_template.format(stem="X", ext="y")
            except (KeyError, IndexError, ValueError) as exc:
                raise ValueError(
                    f"output_template is invalid: {self.output_template!r} "
                    f"({exc}); only {{stem}} and {{ext}} placeholders are "
                    f"allowed") from exc

    # -- serialization ------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe plain dict (enums become their string values)."""
        out: dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            out[f.name] = value.value if isinstance(value, Enum) else value
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        """Build from a :meth:`to_dict` payload; unknown keys are refused."""
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown settings keys: {sorted(unknown)}")
        return cls(**data)

    @property
    def ext_allowlist(self) -> frozenset[str] | None:
        """Parsed ``ext_filter`` as lowercase extensions, or None for all."""
        if not self.ext_filter.strip():
            return None
        return frozenset(
            e.strip().lower() for e in self.ext_filter.split(",") if e.strip())

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


@dataclass
class RunResult:
    """Typed replacement for v1's result dict."""

    total: int = 0
    success: int = 0
    failed: int = 0
    skipped: int = 0
    cancelled: int = 0
    failed_files: list[str] = field(default_factory=list)
    stats: list[dict[str, Any]] = field(default_factory=list)
    saved_bytes: int = 0
    saved_by_ext: list[dict[str, Any]] = field(default_factory=list)
    elapsed: float = 0.0


def _range(name: str, value: int, lo: int, hi: int) -> None:
    if not lo <= value <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}], got {value!r}")
