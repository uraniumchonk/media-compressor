"""Tests for src.ffmpeg_util: find_ffmpeg, probe, build_video_cmd."""
from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

import pytest

from src.ffmpeg_util import find_ffmpeg, probe, build_video_cmd


# --- find_ffmpeg -------------------------------------------------------------

def test_find_ffmpeg_found():
    with mock.patch("src.ffmpeg_util.shutil.which", return_value="/usr/bin/ffmpeg"):
        assert find_ffmpeg() == "/usr/bin/ffmpeg"


def test_find_ffmpeg_not_found():
    with mock.patch("src.ffmpeg_util.shutil.which", return_value=None):
        assert find_ffmpeg() is None


# --- build_video_cmd ---------------------------------------------------------

def test_build_video_cmd_nvenc_h264():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="h264_nvenc", container="mp4", crf=23, audio_codec="aac",
    )
    assert "h264_nvenc" in cmd
    assert "-cq" in cmd and "23" in cmd
    assert "-c:a" in cmd and "copy" in cmd
    assert "-movflags" in cmd and "+faststart" in cmd
    # NVENC: CUDA hwaccel decode is used.
    assert "-hwaccel" in cmd and "cuda" in cmd


def test_build_video_cmd_x264():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="libx264", container="mp4", crf=23, audio_codec="aac",
    )
    assert "libx264" in cmd
    assert "-crf" in cmd and "23" in cmd
    assert "-cq" not in cmd
    # CPU codec: no CUDA hwaccel (must work without a free GPU).
    assert "-hwaccel" not in cmd


def test_build_video_cmd_audio_reencode():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="h264_nvenc", container="mp4", crf=23, audio_codec="opus",
    )
    assert "-c:a" in cmd and "aac" in cmd
    assert "copy" not in cmd


def test_build_video_cmd_no_audio():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="h264_nvenc", container="mp4", crf=23, audio_codec=None,
    )
    assert "-an" in cmd


def test_build_video_cmd_mkv_no_faststart():
    cmd = build_video_cmd(
        input=Path("in.mkv"), output=Path("out.mkv"),
        codec="h264_nvenc", container="mkv", crf=23, audio_codec="aac",
    )
    assert "-movflags" not in cmd


def test_build_video_cmd_custom_preset():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="libx264", container="mp4", crf=23, audio_codec="aac",
        preset="veryfast",
    )
    i = cmd.index("-preset")
    assert cmd[i + 1] == "veryfast"


def test_build_video_cmd_nvenc_ignores_preset():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="h264_nvenc", container="mp4", crf=23, audio_codec="aac",
        preset="veryfast",
    )
    i = cmd.index("-preset")
    assert cmd[i + 1] == "p4"  # NVENC keeps its own preset


def test_build_video_cmd_audio_bitrate():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="libx264", container="mp4", crf=23, audio_codec="opus",
        audio_bitrate=128,
    )
    i = cmd.index("-b:a")
    assert cmd[i + 1] == "128k"


def test_build_video_cmd_max_height():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="libx264", container="mp4", crf=23, audio_codec="aac",
        max_height=1080,
    )
    i = cmd.index("-vf")
    # min(ih,1080) with escaped comma: never upscales, width auto/even.
    assert cmd[i + 1] == r"scale=-2:min(ih\,1080)"


def test_build_video_cmd_no_max_height():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"),
        codec="libx264", container="mp4", crf=23, audio_codec="aac",
        max_height=0,
    )
    assert "-vf" not in cmd


def test_build_video_cmd_nvenc_mp4_with_height_limit():
    cmd = build_video_cmd(
        input=Path("in.MP4"), output=Path("out.mp4"),
        codec="h264_nvenc", container="mp4", crf=23, audio_codec="aac",
        max_height=1080,
    )
    assert "-hwaccel" not in cmd
    assert cmd[cmd.index("-c:v") + 1] == "h264_nvenc"
    assert cmd[cmd.index("-vf") + 1] == r"scale=-2:min(ih\,1080)"
    assert cmd[cmd.index("-pix_fmt") + 1] == "yuv420p"


def test_nvenc_deinterlaces_before_scaling():
    cmd = build_video_cmd(
        input=Path("in.mp4"), output=Path("out.mp4"), codec="h264_nvenc",
        container="mp4", crf=23, audio_codec="aac", max_height=1080,
        deinterlace=True,
    )
    assert "-hwaccel" not in cmd
    assert cmd[cmd.index("-vf") + 1] == (
        r"bwdif=mode=send_frame:parity=auto:deint=interlaced,scale=-2:min(ih\,1080)"
    )


# --- probe -------------------------------------------------------------------

def _fake_run(stdout: bytes, returncode: int = 0, stderr: bytes = b""):
    m = mock.Mock()
    m.returncode = returncode
    m.stdout = stdout
    m.stderr = stderr
    return m


def test_probe():
    payload = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264"},
            {"codec_type": "audio", "codec_name": "aac"},
        ]
    }
    with mock.patch("src.ffmpeg_util.subprocess.run",
                    return_value=_fake_run(json.dumps(payload).encode())):
        result = probe(Path("in.mp4"))
    assert result["audio_codec"] == "aac"
    assert result["video_codec"] == "h264"
    assert result["interlaced"] is False


def test_probe_no_audio():
    payload = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264"},
        ]
    }
    with mock.patch("src.ffmpeg_util.subprocess.run",
                    return_value=_fake_run(json.dumps(payload).encode())):
        result = probe(Path("in.mp4"))
    assert result["audio_codec"] is None
    assert result["video_codec"] == "h264"


def test_probe_failure_raises():
    with mock.patch("src.ffmpeg_util.subprocess.run",
                    return_value=_fake_run(b"", returncode=1, stderr=b"boom")):
        with pytest.raises(RuntimeError):
            probe(Path("bad.mp4"))


def test_probe_timeout_raises():
    """A hung ffprobe must fail the file (RuntimeError), not hang the run."""
    import subprocess as sp
    with mock.patch("src.ffmpeg_util.subprocess.run",
                    side_effect=sp.TimeoutExpired(cmd="ffprobe", timeout=1)):
        with pytest.raises(RuntimeError, match="timed out"):
            probe(Path("stuck.mp4"), timeout=1)
