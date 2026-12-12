"""testlevels: level tables + runners (video via fakes, images real)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import PIL.Image
import pytest

from mc import testlevels as tl
from mc.errors import McError, ToolNotFound
from mc.models import MediaInfo
from mc.testlevels import (
    IMAGE_LEVELS,
    PNG_LOSSY_LEVELS,
    VIDEO_LEVELS,
    LevelResult,
    make_test_output_dir,
    run_image_levels,
    run_levels,
    run_video_levels,
)


def _noisy_png(path: Path, size=(96, 96)) -> Path:
    img = PIL.Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    img.save(path)
    return path


# -- tables (v1 parity) ---------------------------------------------------------

def test_video_levels_parity():
    assert len(VIDEO_LEVELS) == 12
    assert VIDEO_LEVELS[0] == ("CRF 18 (high)", "crf", 18, None)
    assert VIDEO_LEVELS[7] == ("CRF 35 (smallest)", "crf", 35, None)
    assert VIDEO_LEVELS[8] == ("4 Mbps", "bitrate", 0, 4000)
    assert VIDEO_LEVELS[-1] == ("16 Mbps", "bitrate", 0, 16000)


def test_image_levels_parity():
    assert len(IMAGE_LEVELS) == 8
    assert IMAGE_LEVELS[0] == ("Q30", 30)
    assert IMAGE_LEVELS[-1] == ("Q100", 100)
    assert PNG_LOSSY_LEVELS == (1, 3, 5, 7, 9)


# -- image levels (real Pillow) ---------------------------------------------------

def test_run_image_levels_png_full_set(tmp_path):
    src = _noisy_png(tmp_path / "photo.png")
    out = tmp_path / "levels"
    logs: list[str] = []
    results = run_image_levels(src, out, log_cb=logs.append)
    assert len(results) == 8 + 1 + 5          # jpeg + lossless + 5 lossy
    assert all(r.ok for r in results)
    for label in ("Q30", "Q100"):
        assert (out / f"test_{label}.jpg").exists()
    assert (out / "test_png_lossless.png").exists()
    for s in PNG_LOSSY_LEVELS:
        assert (out / f"test_png_lossy_s{s}.png").exists()
    assert any("Original:" in line for line in logs)
    assert any("PNG 壓縮比較" in line for line in logs)
    assert any("Output dir:" in line for line in logs)


def test_run_image_levels_jpeg_has_no_png_section(tmp_path):
    src = tmp_path / "photo.jpg"
    PIL.Image.new("RGB", (32, 32), (70, 80, 90)).save(src, "JPEG")
    out = tmp_path / "levels"
    results = run_image_levels(src, out)
    assert len(results) == 8
    assert not (out / "test_png_lossless.png").exists()


# -- video levels (fake subprocess boundary) ---------------------------------------

class _FakeProc:
    def __init__(self, returncode=0, stderr=b""):
        self.returncode = returncode
        self.stderr = stderr


@pytest.fixture
def fake_video_env(monkeypatch):
    monkeypatch.setattr(tl, "find_ffmpeg", lambda: "/fake/ffmpeg")
    monkeypatch.setattr(
        tl, "probe",
        lambda path, timeout=120: MediaInfo(audio_codec="aac",
                                            interlaced=True))
    captured: list = []

    def set_runner(runner):
        monkeypatch.setattr(tl.subprocess, "run", runner)

    def ok_runner(argv, capture_output=True, timeout=None):
        captured.append(list(argv))
        Path(argv[-1]).write_bytes(b"v" * 700)
        return _FakeProc()

    return {"captured": captured, "set_runner": set_runner,
            "ok_runner": ok_runner}


def test_run_video_levels_all_levels(tmp_path, fake_video_env):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 1000)
    out = tmp_path / "levels"
    out.mkdir()
    fake_video_env["set_runner"](fake_video_env["ok_runner"])
    logs: list[str] = []
    results = run_video_levels(src, out, "h264_nvenc", log_cb=logs.append)
    assert len(results) == 12
    assert all(r.ok for r in results)
    assert (out / "test_CRF_18_high.mp4").exists()      # sanitize_label
    assert (out / "test_16_Mbps.mp4").exists()
    argv = fake_video_env["captured"][0]
    assert argv[0] == "/fake/ffmpeg"
    assert ["-c:v", "h264_nvenc"] == argv[argv.index("-c:v"):
                                          argv.index("-c:v") + 2]
    # interlaced probe -> bwdif filter -> no hwaccel
    assert "-hwaccel" not in argv
    assert any("bwdif" in tok for tok in argv)
    # bitrate level carries the target rate
    br_argv = fake_video_env["captured"][8]             # "4 Mbps"
    assert ["-b:v", "4000k"] == br_argv[br_argv.index("-b:v"):
                                        br_argv.index("-b:v") + 2]
    assert any("4 Mbps" in line for line in logs)


def test_run_video_levels_failed_level_continues(tmp_path, fake_video_env):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 1000)
    out = tmp_path / "levels"
    out.mkdir()

    def flaky(argv, capture_output=True, timeout=None):
        if "-cq" in argv and argv[argv.index("-cq") + 1] == "18":
            return _FakeProc(1, b"encoder exploded")
        Path(argv[-1]).write_bytes(b"v" * 700)
        return _FakeProc()

    fake_video_env["set_runner"](flaky)
    results = run_video_levels(src, out, "h264_nvenc")
    failed = [r for r in results if not r.ok]
    assert len(failed) == 1
    assert "FAILED" in failed[0].error
    assert len(results) == 12


def test_run_video_levels_timeout(tmp_path, fake_video_env):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 1000)
    out = tmp_path / "levels"
    out.mkdir()

    def stuck(argv, capture_output=True, timeout=None):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=timeout)

    fake_video_env["set_runner"](stuck)
    results = run_video_levels(src, out, "h264_nvenc")
    assert all(r.error == "TIMEOUT" for r in results)


def test_run_video_levels_missing_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(tl, "find_ffmpeg", lambda: None)
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"x")
    with pytest.raises(ToolNotFound):
        run_video_levels(src, tmp_path, "h264_nvenc")


# -- dispatch ----------------------------------------------------------------------

def test_run_levels_dispatch_image(tmp_path):
    src = _noisy_png(tmp_path / "a.png", size=(32, 32))
    results = run_levels(src, "image", output_dir=tmp_path / "out")
    assert len(results) == 14


def test_run_levels_unknown_kind_raises(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("x")
    with pytest.raises(McError):
        run_levels(src, "unknown")


def test_test_output_dir(tmp_path):
    src = tmp_path / "a.png"
    out = make_test_output_dir(src)
    assert out == tmp_path / "__test_output__"
    assert out.is_dir()
