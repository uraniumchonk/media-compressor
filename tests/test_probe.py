"""Probe: typed parsing, error taxonomy, cp950-safe decoding (v1 parity)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mc import probe as probe_mod
from mc.errors import ProbeError, ToolNotFound
from mc.models import MediaInfo
from mc.probe import find_ffmpeg, find_ffprobe, probe


def _fake_run(stdout: bytes, returncode: int = 0, stderr: bytes = b""):
    return MagicMock(returncode=returncode, stdout=stdout, stderr=stderr)


def _streams_json(streams) -> bytes:
    return json.dumps({"streams": streams}).encode("utf-8")


@pytest.fixture
def patched(monkeypatch):
    """Patch find_ffprobe + subprocess.run; return the run mock setter."""
    monkeypatch.setattr(probe_mod, "find_ffprobe", lambda: "/usr/bin/ffprobe")
    run = MagicMock()
    monkeypatch.setattr(probe_mod.subprocess, "run", run)
    return run


def test_probe_parses_streams(patched, tmp_path):
    patched.return_value = _fake_run(_streams_json([
        {"codec_type": "video", "codec_name": "hevc", "field_order": "tt",
         "bit_rate": "8000000", "width": 1920, "height": 1080},
        {"codec_type": "audio", "codec_name": "aac"},
        {"codec_type": "audio", "codec_name": "opus"},   # second audio: ignored
        {"codec_type": "subtitle", "codec_name": "subrip"},
        {"codec_type": "subtitle", "codec_name": None},  # -> "unknown"
    ]))
    info = probe(tmp_path / "v.mkv")
    assert info == MediaInfo(
        video_codec="hevc", audio_codec="aac", video_bitrate_bps=8_000_000,
        interlaced=True, subtitle_codecs=("subrip", "unknown"),
        width=1920, height=1080)


def test_probe_no_streams_gives_nones(patched, tmp_path):
    patched.return_value = _fake_run(_streams_json([]))
    info = probe(tmp_path / "empty.mp4")
    assert info.video_codec is None
    assert info.audio_codec is None
    assert info.video_bitrate_bps is None
    assert info.interlaced is False
    assert info.subtitle_codecs == ()
    assert info.width is None and info.height is None


def test_probe_progressive_not_interlaced(patched, tmp_path):
    patched.return_value = _fake_run(_streams_json([
        {"codec_type": "video", "codec_name": "h264", "field_order": "progressive"}]))
    assert probe(tmp_path / "v.mp4").interlaced is False


@pytest.mark.parametrize("order", ["tt", "bb", "tb", "bt"])
def test_probe_interlaced_orders(patched, tmp_path, order):
    patched.return_value = _fake_run(_streams_json([
        {"codec_type": "video", "codec_name": "h264", "field_order": order}]))
    assert probe(tmp_path / "v.mp4").interlaced is True


def test_probe_failure_raises_probe_error_with_stderr(patched, tmp_path):
    patched.return_value = _fake_run(b"", returncode=1,
                                     stderr=b"Invalid data found when input processing")
    with pytest.raises(ProbeError, match="ffprobe failed"):
        probe(tmp_path / "broken.mp4")


def test_probe_timeout_raises(patched, tmp_path):
    patched.side_effect = subprocess.TimeoutExpired(cmd="ffprobe", timeout=120)
    with pytest.raises(ProbeError, match="timed out"):
        probe(tmp_path / "stuck.mp4", timeout=120)


def test_probe_bad_json_raises(patched, tmp_path):
    patched.return_value = _fake_run(b"{not json")
    with pytest.raises(ProbeError, match="unreadable JSON"):
        probe(tmp_path / "v.mp4")


def test_probe_missing_tool_raises_tool_not_found(monkeypatch, tmp_path):
    monkeypatch.setattr(probe_mod, "find_ffprobe", lambda: None)
    with pytest.raises(ToolNotFound, match="ffprobe not found"):
        probe(tmp_path / "v.mp4")


def test_probe_decodes_utf8_bytes_not_locale(patched, tmp_path):
    # cp950-safety: stderr/stdout are bytes; non-ASCII must not crash decode.
    payload = json.dumps({"streams": [
        {"codec_type": "video", "codec_name": "h264"}],
        "title": "繁中檔名✓"}).encode("utf-8")
    patched.return_value = _fake_run(payload)
    info = probe(tmp_path / "繁中.mp4")
    assert info.video_codec == "h264"


def test_find_tools_on_path():
    # This machine has ffmpeg installed; the helper must not raise either way.
    assert find_ffmpeg() is None or Path(find_ffmpeg()).exists()
    assert find_ffprobe() is None or Path(find_ffprobe()).exists()
