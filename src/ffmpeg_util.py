"""ffmpeg/ffprobe helpers for Media Compressor."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

_AVCHD_CONTAINERS = {"mts", "m2ts"}
_MP4_SUBTITLE_CODECS = {"mov_text", "subrip", "text"}

# Audio codecs each target container can carry without re-encoding.
SUPPORTED_AUDIO = {
    "mp4": {"aac", "ac3", "mp3", "alac"},
    "mov": {"aac", "ac3", "mp3", "alac"},
    "mkv": {"aac", "ac3", "opus", "vorbis", "flac", "mp3"},
    "m2ts": {"ac3"},
}

# Video encoder flags per codec. NVENC uses -cq; CPU encoders use -crf.
_NVENC = {
    "h264_nvenc": "h264_nvenc",
    "hevc_nvenc": "hevc_nvenc",
    "av1_nvenc": "av1_nvenc",
}
_CPU = {
    "libx264": ("libx264", "medium"),
    "libx265": ("libx265", "medium"),
    "libsvtav1": ("libsvtav1", "4"),
}


def find_ffmpeg() -> str | None:
    """Return the ffmpeg executable path from PATH, or None if absent."""
    return shutil.which("ffmpeg")


def resolve_video_container(path: Path, container: str, codec: str,
                            subtitles: tuple[str, ...]) -> str:
    """Choose an output container that can carry the chosen video and subtitles."""
    target = path.suffix.lower().lstrip(".") if container == "keep" else container
    if target == "webm" and codec not in {"av1_nvenc", "libsvtav1"}:
        target = "mp4"
    if subtitles:
        supported = {
            "mp4": _MP4_SUBTITLE_CODECS, "mov": _MP4_SUBTITLE_CODECS,
            "webm": {"webvtt"}, "mts": {"hdmv_pgs_subtitle"},
            "m2ts": {"hdmv_pgs_subtitle"},
        }
        if target != "mkv" and not set(subtitles) <= supported.get(target, set()):
            return "mkv"
    return target


def probe(path: Path, timeout: int = 120) -> dict:
    """Probe a media file and return its audio/video codec names.

    Returns a dict with keys "audio_codec" and "video_codec" (each a codec
    name string or None when no such stream exists). Raises RuntimeError if
    ffprobe fails or hangs past ``timeout`` seconds (a stuck ffprobe must
    fail the file, not the whole run).
    """
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json", "-show_streams", "-show_format",
        str(path),
    ]
    # bytes + explicit UTF-8 decode: ffprobe emits UTF-8 JSON, but on
    # Traditional-Chinese Windows text=True would use cp950 and crash.
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"ffprobe timed out for {path} after {timeout}s")
    if result.returncode != 0:
        raise RuntimeError(
            f"ffprobe failed for {path}: "
            f"{result.stderr.decode('utf-8', errors='replace').strip()}"
        )
    data = json.loads(result.stdout.decode("utf-8", errors="replace"))
    audio_codec = None
    video_codec = None
    video_bitrate = None
    interlaced = False
    subtitles = []
    for stream in data.get("streams", []):
        codec_type = stream.get("codec_type")
        if codec_type == "audio" and audio_codec is None:
            audio_codec = stream.get("codec_name")
        elif codec_type == "subtitle":
            subtitles.append(stream.get("codec_name") or "unknown")
        elif codec_type == "video" and video_codec is None:
            video_codec = stream.get("codec_name")
            interlaced = stream.get("field_order") in {"tt", "bb", "tb", "bt"}
            br = stream.get("bit_rate")
            if br:
                video_bitrate = int(br)
    return {
        "audio_codec": audio_codec,
        "video_codec": video_codec,
        "video_bitrate": video_bitrate,  # bits/s or None
        "interlaced": interlaced,
        "subtitle_codecs": tuple(subtitles),
        "duration": data.get("format", {}).get("duration"),
    }


def build_video_cmd(
    input: Path,
    output: Path,
    codec: str,
    container: str,
    crf: int,
    audio_codec: str | None,
    mode: str = "crf",
    target_bitrate_k: int | None = None,
    preset: str = "medium",
    audio_bitrate: int = 192,
    max_height: int = 0,
    deinterlace: bool = False,
    subtitles: tuple[str, ...] = (),
) -> list[str]:
    """Build the ffmpeg command list for transcoding a video file.

    mode: "crf" (quality-based) or "bitrate" (target bitrate).
    target_bitrate_k: target video bitrate in kbps (only for bitrate mode).
    preset: x264/x265 speed preset (ultrafast..veryslow); ignored for NVENC.
    audio_bitrate: audio bitrate in kbps when the audio must be re-encoded.
    max_height: 0 = no limit; otherwise scale down (never up) to this height.
    deinterlace: apply bwdif to frames marked as interlaced before scaling.
    """
    source_container = input.suffix.lower().lstrip(".")
    target_container = source_container if container == "keep" else container
    if target_container in _AVCHD_CONTAINERS:
        target_container = "m2ts"
    resize = max_height > 0
    filters = []
    if deinterlace:
        filters.append("bwdif=mode=send_frame:parity=auto:deint=interlaced")
    if resize:
        # Keep the aspect ratio and never upscale.
        filters.append(rf"scale=-2:min(ih\,{max_height})")
    cmd = ["ffmpeg", "-y"]
    # Decode M2TS in software for codec coverage. Software filters also
    # need frames in system memory regardless of the input container.
    if codec in _NVENC and source_container not in _AVCHD_CONTAINERS and not filters:
        cmd += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
    cmd += ["-i", str(input)]

    # Video encoder.
    if mode == "bitrate" and target_bitrate_k is not None:
        # Bitrate mode: use -b:v instead of -cq/-crf
        if codec in _NVENC:
            cmd += [
                "-c:v", codec,
                "-b:v", f"{target_bitrate_k}k",
                "-maxrate", f"{int(target_bitrate_k * 1.5)}k",
                "-bufsize", f"{target_bitrate_k * 2}k",
                "-preset", "p4",
            ]
        elif codec in _CPU:
            encoder, _default_preset = _CPU[codec]
            cmd += [
                "-c:v", encoder,
                "-b:v", f"{target_bitrate_k}k",
                "-maxrate", f"{int(target_bitrate_k * 1.5)}k",
                "-bufsize", f"{target_bitrate_k * 2}k",
                "-preset", preset,
            ]
        else:
            raise ValueError(f"Unsupported video codec: {codec}")
    else:
        # CRF mode (default)
        if codec in _NVENC:
            cmd += [
                "-c:v", codec,
                "-rc", "vbr", "-cq", str(crf), "-b:v", "0",
                "-preset", "p4",
            ]
        elif codec in _CPU:
            encoder, _default_preset = _CPU[codec]
            cmd += ["-c:v", encoder, "-crf", str(crf), "-preset", preset]
        else:
            raise ValueError(f"Unsupported video codec: {codec}")

    # Audio handling.
    if audio_codec is None:
        cmd += ["-an"]
    elif audio_codec in SUPPORTED_AUDIO.get(target_container, set()):
        cmd += ["-c:a", "copy"]
    elif target_container == "m2ts":
        # AC-3 only accepts specific bitrates.
        ac3_bitrates = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160,
                        192, 224, 256, 320, 384, 448, 512)
        ac3_bitrate = min(ac3_bitrates, key=lambda rate: abs(rate - audio_bitrate))
        cmd += ["-c:a", "ac3", "-b:a", f"{ac3_bitrate}k"]
    elif target_container == "webm":
        cmd += ["-c:a", "libopus", "-b:a", f"{audio_bitrate}k"]
    else:
        cmd += ["-c:a", "aac", "-b:a", f"{audio_bitrate}k"]

    # Map first video + optional audio stream.
    cmd += ["-map", "0:v:0", "-map", "0:a?"]
    if subtitles:
        cmd += ["-map", "0:s", "-c:s", "copy"]
        if target_container in ("mp4", "mov"):
            cmd += ["-c:s", "mov_text"]
        elif target_container == "mkv":
            cmd += ["-map", "0:t?", "-c:t", "copy"]
            for index, subtitle_codec in enumerate(subtitles):
                if subtitle_codec == "mov_text":
                    cmd += [f"-c:s:{index}", "srt"]

    if filters:
        cmd += ["-vf", ",".join(filters)]
        if codec == "h264_nvenc":
            # Use 8-bit 4:2:0 for H.264 output on NVENC cards such as GTX 1660.
            cmd += ["-pix_fmt", "yuv420p"]

    # Container-specific flags.
    if target_container in ("mp4", "mov"):
        cmd += ["-movflags", "+faststart"]
    elif target_container == "m2ts":
        cmd += ["-f", "mpegts", "-mpegts_m2ts_mode", "1"]

    cmd += [str(output)]
    return cmd
