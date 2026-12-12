"""Decision layer: MediaInfo + Settings -> fully resolved ffmpeg argv.

Pure functions only — no subprocess, no filesystem writes. This is what
makes ``--dry-run`` possible and what lets the whole compression strategy
be unit-tested as an argv matrix without running ffmpeg.

The argv produced here is byte-for-byte the v1 command matrix (same flags,
same order), so behaviour and output stay comparable across versions.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .errors import PlanError
from .models import (
    AC3_VALID_BITRATES,
    AVCHD_CONTAINERS,
    Container,
    DEFAULT_CRF,
    MediaInfo,
    NVENC_RATE_PRESET,
    QUALITY_PRESETS,
    RateMode,
    Settings,
    SUPPORTED_AUDIO,
    SUBTITLE_CONTAINER_SUPPORT,
    VideoCodec,
)

# CPU (non-NVENC) encoders we know how to drive. NVENC encoders are the
# remaining VideoCodec members; anything else cannot be transcoded.
CPU_ENCODERS: dict[VideoCodec, str] = {
    VideoCodec.LIBX264: "libx264",
    VideoCodec.LIBX265: "libx265",
    VideoCodec.LIBSVTAV1: "libsvtav1",
}

# Encoders that can write WebM.
WEBM_ENCODERS = frozenset({VideoCodec.AV1_NVENC, VideoCodec.LIBSVTAV1})


def resolve_video_container(path: Path, container: str | Container,
                            codec: str | VideoCodec,
                            subtitles: tuple[str, ...]) -> str:
    """Choose an output container that can carry the chosen video and subtitles.

    - container "keep" follows the source extension, otherwise the setting.
    - WebM can only carry AV1, so any other encoder falls back to MP4.
    - Subtitles the target container cannot carry force Matroska (MKV
      carries everything). mkv itself is never rewritten.
    """
    container = Container(container)
    codec = VideoCodec(codec)
    target = (path.suffix.lower().lstrip(".")
              if container is Container.KEEP else str(container))
    if target == "webm" and codec not in WEBM_ENCODERS:
        target = "mp4"
    if subtitles:
        if target != "mkv" and not set(subtitles) <= SUBTITLE_CONTAINER_SUPPORT.get(
                target, frozenset()):
            return "mkv"
    return target


def build_video_cmd(
    input: Path,
    output: Path,
    codec: str | VideoCodec,
    container: str | Container,
    crf: int,
    audio_codec: str | None,
    *,
    mode: str | RateMode = RateMode.CRF,
    target_bitrate_k: int | None = None,
    preset: str = "medium",
    audio_bitrate: int = 192,
    max_height: int = 0,
    deinterlace: bool = False,
    subtitles: tuple[str, ...] = (),
) -> list[str]:
    """Build the ffmpeg argv for transcoding one video (argv[0] == "ffmpeg";
    the runner swaps in the resolved executable path).

    mode: CRF (quality-based) or BITRATE (target bitrate); PERCENT is
    resolved to one of those upstream by :func:`make_video_plan`.
    target_bitrate_k: target video bitrate in kbps (bitrate mode only).
    preset: x264/x265 speed preset; NVENC always uses the fixed p4 rate
    preset instead (parity with v1).
    max_height: 0 = no limit; otherwise scale down (never up) to it.
    deinterlace: apply bwdif before scaling.
    Raises :class:`PlanError` (also a ValueError) for unknown codecs.
    """
    try:
        codec = VideoCodec(codec)
    except ValueError:
        raise PlanError(f"Unsupported video codec: {codec!r}") from None
    try:
        container = Container(container)
    except ValueError:
        raise PlanError(f"Unsupported container: {container!r}") from None
    try:
        mode = RateMode(mode)
    except ValueError:
        raise PlanError(f"Unsupported rate mode: {mode!r}") from None

    source_container = input.suffix.lower().lstrip(".")
    target_container = source_container if container is Container.KEEP else str(container)
    if target_container in AVCHD_CONTAINERS:
        target_container = "m2ts"
    resize = max_height > 0

    filters: list[str] = []
    if deinterlace:
        filters.append("bwdif=mode=send_frame:parity=auto:deint=interlaced")
    if resize:
        # Keep the aspect ratio and never upscale.
        filters.append(rf"scale=-2:min(ih\,{max_height})")

    cmd = ["ffmpeg", "-y"]
    # Decode M2TS in software for codec coverage; software filters also
    # need frames in system memory regardless of the input container.
    hwaccel = (codec.is_nvenc
               and source_container not in AVCHD_CONTAINERS
               and not filters)
    if hwaccel:
        cmd += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
    cmd += ["-i", str(input)]

    # -- video encoder -------------------------------------------------------
    if mode is RateMode.BITRATE and target_bitrate_k is not None:
        if codec.is_nvenc or codec in CPU_ENCODERS:
            cmd += [
                "-c:v", str(codec),
                "-b:v", f"{target_bitrate_k}k",
                "-maxrate", f"{int(target_bitrate_k * 1.5)}k",
                "-bufsize", f"{target_bitrate_k * 2}k",
                "-preset", NVENC_RATE_PRESET if codec.is_nvenc else preset,
            ]
        else:
            raise PlanError(f"Unsupported video codec: {codec}")
    else:
        if codec.is_nvenc or codec in CPU_ENCODERS:
            if codec.is_nvenc:
                cmd += ["-c:v", str(codec),
                        "-rc", "vbr", "-cq", str(crf), "-b:v", "0",
                        "-preset", NVENC_RATE_PRESET]
            else:
                cmd += ["-c:v", CPU_ENCODERS[codec],
                        "-crf", str(crf), "-preset", preset]
        else:
            raise PlanError(f"Unsupported video codec: {codec}")

    # -- audio ----------------------------------------------------------------
    if audio_codec is None:
        cmd += ["-an"]
    elif audio_codec in SUPPORTED_AUDIO.get(target_container, frozenset()):
        cmd += ["-c:a", "copy"]
    elif target_container == "m2ts":
        # AC-3 only accepts specific bitrates: snap to the nearest.
        ac3_bitrate = min(AC3_VALID_BITRATES,
                          key=lambda rate: abs(rate - audio_bitrate))
        cmd += ["-c:a", "ac3", "-b:a", f"{ac3_bitrate}k"]
    elif target_container == "webm":
        cmd += ["-c:a", "libopus", "-b:a", f"{audio_bitrate}k"]
    else:
        cmd += ["-c:a", "aac", "-b:a", f"{audio_bitrate}k"]

    # -- stream mapping --------------------------------------------------------
    cmd += ["-map", "0:v:0", "-map", "0:a?"]
    if subtitles:
        cmd += ["-map", "0:s", "-c:s", "copy"]
        if target_container in ("mp4", "mov"):
            cmd += ["-c:s", "mov_text"]
        elif target_container == "mkv":
            cmd += ["-map", "0:t?", "-c:t", "copy"]
            for index, sub_codec in enumerate(subtitles):
                if sub_codec == "mov_text":
                    cmd += [f"-c:s:{index}", "srt"]

    if filters:
        cmd += ["-vf", ",".join(filters)]
        if codec is VideoCodec.H264_NVENC:
            # 8-bit 4:2:0 for H.264 output on NVENC cards such as GTX 1660.
            cmd += ["-pix_fmt", "yuv420p"]

    # -- container-specific flags ----------------------------------------------
    if target_container in ("mp4", "mov"):
        cmd += ["-movflags", "+faststart"]
    elif target_container == "m2ts":
        cmd += ["-f", "mpegts", "-mpegts_m2ts_mode", "1"]

    cmd += [str(output)]
    return cmd


@dataclass(frozen=True)
class VideoPlan:
    """The fully resolved compression decision for one video file.

    Everything the executor needs beyond the file itself: output naming
    (new_ext / container_changed), filters (deinterlaced), rate control
    (rate_mode / crf / target_bitrate_k) and the subtitle set.
    """

    container: Container
    new_ext: str | None          # ".mp4" etc.; None = keep the extension
    container_changed: bool      # True -> never overwrite an existing name
    deinterlaced: bool
    rate_mode: RateMode
    crf: int                     # quality value (unused by bitrate mode)
    target_bitrate_k: int | None
    audio_codec: str | None = None
    subtitle_codecs: tuple[str, ...] = ()

    def command(self, src: Path, tmp: Path, settings: Settings) -> list[str]:
        """Final ffmpeg argv for src -> tmp under these settings."""
        return build_video_cmd(
            src, tmp, settings.video_codec, self.container, self.crf,
            self.audio_codec,
            mode=self.rate_mode,
            target_bitrate_k=self.target_bitrate_k,
            preset=settings.encoder_preset,
            audio_bitrate=settings.audio_bitrate,
            max_height=settings.max_height,
            deinterlace=self.deinterlaced,
            subtitles=self.subtitle_codecs,
        )


def make_video_plan(src: Path, info: MediaInfo, settings: Settings) -> VideoPlan:
    """Resolve every video decision from probe info + settings (pure).

    Mirrors v1 ``pipeline._process_video`` up to (but excluding) execution:
    quality table lookup, custom-CRF override, container resolution,
    percent-mode fallback to CRF when the source bitrate is unknown, and
    the 100 kbps bitrate floor.
    """
    codec = settings.video_codec
    crf = QUALITY_PRESETS[settings.quality].get(
        codec.family, DEFAULT_CRF.get(str(codec), 23))
    if settings.custom_crf_enabled:
        crf = settings.custom_crf

    requested = (src.suffix.lower().lstrip(".")
                 if settings.container is Container.KEEP
                 else str(settings.container))
    target = resolve_video_container(src, settings.container, codec,
                                     info.subtitle_codecs)
    changed = target != requested
    container = Container(target if changed else str(settings.container))
    new_ext = None if container is Container.KEEP else f".{container}"

    mode = settings.mode
    target_bitrate_k: int | None = None
    if mode is RateMode.BITRATE:
        target_bitrate_k = settings.target_bitrate * 1000   # Mbps -> kbps
    elif mode is RateMode.PERCENT:
        if info.video_bitrate_bps is None:
            mode = RateMode.CRF            # unknown source bitrate -> CRF
        else:
            # v2 bug fix: v1 computed target_bitrate_k here but passed
            # mode="percent" downstream, where build_video_cmd only honours
            # mode=="bitrate" — so v1's percent mode silently encoded with
            # CRF and discarded the bitrate. v2 normalizes to BITRATE.
            mode = RateMode.BITRATE
            target_bitrate_k = int(
                info.video_bitrate_bps / 1000
                * settings.target_percent / 100)
            if target_bitrate_k < 100:
                target_bitrate_k = 100     # floor: never plan an unusably low rate

    return VideoPlan(
        container=container,
        new_ext=new_ext,
        container_changed=changed,
        deinterlaced=info.interlaced,
        rate_mode=mode,
        crf=crf,
        target_bitrate_k=target_bitrate_k,
        audio_codec=info.audio_codec,
        subtitle_codecs=info.subtitle_codecs,
    )
