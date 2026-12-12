"""End-to-end with the REAL ffmpeg/ffprobe (CPU encoders only).

Skipped automatically when ffmpeg/ffprobe are absent. Everything here
runs the full stack: scan -> probe -> plan -> runner -> safety ->
pipeline (and the CLI on top of it).

Design notes:
- test videos are generated with lavfi testsrc2 + sine (no sample media
  needed, deterministic content);
- libx264 / libvpx are used explicitly — no NVENC/GPU assumption, so the
  suite behaves the same on any machine with ffmpeg;
- the NVENC argv path is covered by the unit matrix in test_plans.py.
"""
from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

import pytest

from mc import cli
from mc.models import MediaItem, MediaKind, Settings
from mc.pipeline import run_pipeline, verify_files
from mc.probe import find_ffmpeg, find_ffprobe, probe
from mc.testlevels import run_video_levels

needs_ffmpeg = pytest.mark.skipif(
    find_ffmpeg() is None or find_ffprobe() is None,
    reason="ffmpeg/ffprobe not installed")


def _run(cmd: list[str], timeout: int = 180) -> None:
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    assert proc.returncode == 0, \
        proc.stderr.decode("utf-8", "replace")[-400:]


def _make_video(path: Path, seconds: float = 1.0,
                size: str = "128x128") -> Path:
    """Generate a tiny playable test video (color bars + 440 Hz tone)."""
    _run([
        find_ffmpeg(), "-y",
        "-f", "lavfi",
        "-i", f"testsrc2=size={size}:rate=10:duration={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "64k",
        "-movflags", "+faststart",
        str(path),
    ])
    return path


def _item(path: Path) -> MediaItem:
    return MediaItem(path=path.resolve(), kind=MediaKind.VIDEO,
                     size=path.stat().st_size)


# -- probe ------------------------------------------------------------------------

@needs_ffmpeg
def test_probe_real_video(tmp_path):
    src = _make_video(tmp_path / "a.mp4")
    info = probe(src)
    assert info.video_codec == "h264"
    assert info.audio_codec == "aac"
    assert info.video_bitrate_bps and info.video_bitrate_bps > 0
    assert (info.width, info.height) == (128, 128)
    assert info.interlaced is False
    assert info.subtitle_codecs == ()


# -- full pipeline -----------------------------------------------------------------

@needs_ffmpeg
def test_full_pipeline_video_in_place(tmp_path):
    src = _make_video(tmp_path / "clip.mp4")
    before_size = src.stat().st_size
    item = _item(src)
    logs: list[str] = []
    settings = Settings(video_codec="libx264", encoder_preset="ultrafast",
                        skip_larger=False, backup=True,
                        video_workers=1, image_workers=1)
    result = run_pipeline([item], settings, log_cb=logs.append)

    assert result.success == 1 and result.failed == 0
    assert src.exists()                                # replaced in place
    info = probe(src)
    assert info.video_codec == "h264" and info.audio_codec == "aac"
    assert verify_files([item]).ok

    backup = tmp_path / "__backup__" / "clip.mp4"
    assert backup.exists() and backup.stat().st_size == before_size
    assert not list(tmp_path.glob("*_tmp*"))           # no temp litter
    assert result.stats == [{"ext": "MP4", "action": "壓縮", "count": 1}]
    assert any(line.startswith("OK: clip.mp4") for line in logs)


@needs_ffmpeg
def test_percent_mode_end_to_end(tmp_path):
    # v2 bug fix: percent mode must plan a real bitrate (unit level proves
    # the argv; this proves the real encode with that plan succeeds).
    src = _make_video(tmp_path / "clip.mp4", size="320x240")
    info = probe(src)
    assert info.video_bitrate_bps                      # percent needs it
    item = _item(src)
    settings = Settings(video_codec="libx264", encoder_preset="ultrafast",
                        mode="percent", target_percent=50,
                        skip_larger=False,
                        video_workers=1, image_workers=1)
    result = run_pipeline([item], settings)
    assert result.success == 1
    assert probe(src).video_codec == "h264"            # valid output


@needs_ffmpeg
def test_container_change_webm_to_mp4(tmp_path):
    src = tmp_path / "clip.webm"
    proc = subprocess.run([
        find_ffmpeg(), "-y", "-f", "lavfi",
        "-i", "testsrc2=size=128x128:rate=10:duration=1",
        "-c:v", "libvpx", "-b:v", "200k", "-an", str(src),
    ], capture_output=True, timeout=120)
    if proc.returncode != 0:
        pytest.skip("libvpx encoder unavailable")

    item = _item(src)
    logs: list[str] = []
    settings = Settings(video_codec="libx264", encoder_preset="ultrafast",
                        skip_larger=False,
                        video_workers=1, image_workers=1)
    result = run_pipeline([item], settings, log_cb=logs.append)

    assert result.success == 1
    out = tmp_path / "clip.mp4"
    assert out.exists() and not src.exists()
    assert probe(out).video_codec == "h264"
    assert any("using MP4 for video or subtitle compatibility" in line
               for line in logs)
    assert result.stats == [{"ext": "WEBM", "action": "壓縮並轉換為 MP4",
                             "count": 1}]


@needs_ffmpeg
def test_cancel_real_video_leaves_file_untouched(tmp_path):
    src = _make_video(tmp_path / "clip.mp4", seconds=0.5)
    before = src.read_bytes()
    item = _item(src)
    event = threading.Event()
    event.set()
    result = run_pipeline([item],
                          Settings(video_workers=1, image_workers=1),
                          cancel_event=event)
    assert result.cancelled == 1 and result.success == 0
    assert src.read_bytes() == before
    assert not list(tmp_path.glob("*_tmp*"))


# -- test levels + CLI ---------------------------------------------------------------

@needs_ffmpeg
def test_testlevels_video_real(tmp_path):
    src = _make_video(tmp_path / "clip.mp4", seconds=0.5)
    results = run_video_levels(src, tmp_path / "levels", "libx264")
    assert len(results) == 12
    bad = [r for r in results if not r.ok]
    assert not bad, [(r.label, r.error) for r in bad]
    for r in results:
        assert r.path is not None and r.path.exists()
        assert r.size and r.size > 0


@needs_ffmpeg
def test_cli_compress_real_video(tmp_path, capsys):
    src = _make_video(tmp_path / "clip.mp4", seconds=0.5)
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({
        "video_codec": "libx264",
        "encoder_preset": "ultrafast",
        "skip_larger": False,
    }), encoding="utf-8")
    assert cli.main(["compress", str(src), "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert "成功: 1" in out
    assert "檔案驗證: 1/1" in out
    assert probe(src).video_codec == "h264"
