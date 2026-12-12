"""ffprobe wrapper: typed MediaInfo, hard timeout, cp950-safe decoding.

v1 returned a raw dict and let FileNotFoundError escape when ffprobe was
missing; v2 raises :class:`ToolNotFound` / :class:`ProbeError` with clear
messages, and adds width/height to the probe result (same ffprobe call).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from .errors import ProbeError, ToolNotFound
from .models import MediaInfo

_INTERLACED_FIELD_ORDERS = frozenset({"tt", "bb", "tb", "bt"})


def find_ffmpeg() -> str | None:
    """Return the ffmpeg executable path from PATH, or None if absent."""
    return shutil.which("ffmpeg")


def find_ffprobe() -> str | None:
    """Return the ffprobe executable path from PATH, or None if absent."""
    return shutil.which("ffprobe")


def probe(path: Path, timeout: int = 120) -> MediaInfo:
    """Probe a media file and return its typed :class:`MediaInfo`.

    Raises :class:`ToolNotFound` when ffprobe is missing, :class:`ProbeError`
    when ffprobe fails, hangs past ``timeout`` seconds, or returns output
    that is not JSON (a stuck or broken probe must fail the file, not the
    whole run).

    Decoding note (parity with v1): ffprobe emits UTF-8, but on Traditional-
    Chinese Windows the locale codec is cp950 — a text-mode pipe would raise
    UnicodeDecodeError. stdout/stderr are therefore handled as bytes and
    decoded explicitly with ``errors="replace"``.
    """
    exe = find_ffprobe()
    if exe is None:
        raise ToolNotFound("ffprobe not found on PATH (install ffmpeg)")

    cmd = [exe, "-v", "quiet", "-print_format", "json",
           "-show_streams", str(path)]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ProbeError(f"ffprobe timed out for {path} after {timeout}s") from None
    except OSError as exc:
        raise ProbeError(f"ffprobe could not run for {path}: {exc}") from exc

    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        raise ProbeError(f"ffprobe failed for {path}: {stderr}")

    try:
        data = json.loads(result.stdout.decode("utf-8", errors="replace"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProbeError(f"ffprobe returned unreadable JSON for {path}: {exc}") from exc

    video_codec: str | None = None
    audio_codec: str | None = None
    video_bitrate: int | None = None
    interlaced = False
    subtitles: list[str] = []
    width: int | None = None
    height: int | None = None

    for stream in data.get("streams", []):
        codec_type = stream.get("codec_type")
        if codec_type == "audio" and audio_codec is None:
            audio_codec = stream.get("codec_name")
        elif codec_type == "subtitle":
            subtitles.append(stream.get("codec_name") or "unknown")
        elif codec_type == "video" and video_codec is None:
            video_codec = stream.get("codec_name")
            interlaced = stream.get("field_order") in _INTERLACED_FIELD_ORDERS
            bitrate = stream.get("bit_rate")
            if bitrate:
                video_bitrate = int(bitrate)
            stream_width = stream.get("width")
            stream_height = stream.get("height")
            if stream_width:
                width = int(stream_width)
            if stream_height:
                height = int(stream_height)

    return MediaInfo(
        video_codec=video_codec,
        audio_codec=audio_codec,
        video_bitrate_bps=video_bitrate,
        interlaced=interlaced,
        subtitle_codecs=tuple(subtitles),
        width=width,
        height=height,
    )
