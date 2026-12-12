"""pipeline: orchestration contracts (v1 parity), fast headless tests.

Images run for real through Pillow; video decisions run for real but the
ffmpeg boundary is monkeypatched (probe / find_ffmpeg / run_ffmpeg), so
these tests are platform-independent and fast. Real-ffmpeg end-to-end
coverage lives in test_integration_real.py.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import PIL.Image
import pytest

from mc import pipeline as pipeline_mod
from mc.errors import McError, TranscodeError
from mc.models import ItemStatus, MediaInfo, MediaItem, MediaKind, Settings
from mc.pipeline import delete_backups, run_pipeline, verify_files
from mc.safety import BACKUP_DIR
from mc.scanner import classify

FAKE_FFMPEG = "/fake/ffmpeg"


def _noisy_png(path: Path, size=(96, 96)) -> Path:
    img = PIL.Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    img.save(path)
    return path


def _solid_png(path: Path, size=(64, 64), color=(10, 20, 30)) -> Path:
    PIL.Image.new("RGB", size, color).save(path)
    return path


def _item(path: Path) -> MediaItem:
    path = Path(path)
    return MediaItem(path=path.resolve(), kind=classify(path.suffix),
                     size=path.stat().st_size)


def _fake_runner(write_size: int, *, fail: Exception | None = None,
                capture: list | None = None):
    def _run(argv, *, cancel_event=None, poll_interval=0.1):
        if capture is not None:
            capture.append(list(argv))
        if fail is not None:
            raise fail
        Path(argv[-1]).write_bytes(b"z" * write_size)
    return _run


@pytest.fixture
def video_env(monkeypatch):
    """Point the video path at fakes; return a setter for the runner."""
    monkeypatch.setattr(pipeline_mod, "find_ffmpeg", lambda: FAKE_FFMPEG)
    monkeypatch.setattr(pipeline_mod, "probe",
                        lambda path, timeout=120: MediaInfo(audio_codec="aac"))
    holder = {}

    def set_runner(runner):
        monkeypatch.setattr(pipeline_mod, "run_ffmpeg", runner)

    holder["set_runner"] = set_runner
    return holder


# -- image pipeline (real Pillow) ----------------------------------------------

def test_png_to_jpg_end_to_end(tmp_path):
    src = _noisy_png(tmp_path / "photo.png")
    orig = src.read_bytes()
    logs: list[str] = []
    result = run_pipeline([_item(src)],
                          Settings(image_out="jpg", image_quality=10,
                                   skip_larger=False),
                          log_cb=logs.append)
    out = tmp_path / "photo.jpg"
    assert result.success == 1 and result.failed == 0
    assert out.exists() and not src.exists()
    item_kind_done = result.stats[0]
    assert item_kind_done == {"ext": "PNG", "action": "壓縮並轉換為 JPG",
                              "count": 1}
    assert result.saved_bytes > 0                     # noise png -> tiny jpg
    assert result.saved_by_ext[0]["ext"] == "PNG"
    assert any(line.startswith("OK: photo.png") for line in logs)


def test_negative_savings_excluded_from_saved_by_ext(tmp_path):
    src = _solid_png(tmp_path / "solid.png")          # ~150 B png
    result = run_pipeline([_item(src)],
                          Settings(image_out="jpg", image_quality=95,
                                   skip_larger=False))
    # a solid-color JPEG is bigger than the tiny PNG -> negative saving
    assert result.saved_bytes < 0
    assert result.saved_by_ext == []                  # only positive kept


def test_skip_larger_keeps_original(tmp_path):
    # Source saved with the pipeline's own encode options -> the re-encode
    # is byte-identical -> the size can never shrink -> skip must trigger.
    src = tmp_path / "solid.png"
    PIL.Image.new("RGB", (64, 64), (10, 20, 30)).save(src, optimize=True)
    before = src.read_bytes()
    result = run_pipeline([_item(src)], Settings(skip_larger=True))
    assert result.skipped == 1 and result.success == 0
    assert src.read_bytes() == before                 # untouched
    assert list(tmp_path.glob("*_tmp*")) == []        # no temp litter


def test_backup_verify_delete_backups(tmp_path):
    src = _solid_png(tmp_path / "photo.png")
    before = src.read_bytes()
    result = run_pipeline([_item(src)],
                          Settings(backup=True, skip_larger=False,
                                   image_out="jpg", image_quality=50))
    assert result.success == 1
    backup = tmp_path / BACKUP_DIR / "photo.png"
    assert backup.exists() and backup.read_bytes() == before
    v = verify_files([_item(tmp_path / "photo.jpg")])
    assert v.ok and v.start == 1 and v.end == 1
    # delete_backups keys on the ORIGINAL source path (where the backup
    # was written), even though the source file is already replaced.
    original_item = MediaItem(path=src.resolve(), kind=MediaKind.IMAGE,
                              size=0)
    deleted = delete_backups([original_item])
    assert deleted and not backup.parent.exists()


def test_output_template_renames(tmp_path):
    src = _solid_png(tmp_path / "photo.png")
    run_pipeline([_item(src)],
                 Settings(output_template="{stem}_c.{ext}",
                          skip_larger=False))
    assert (tmp_path / "photo_c.png").exists()
    assert not src.exists()


def test_unknown_kind_skipped_not_counted(tmp_path):
    ini = tmp_path / "desktop.ini"
    ini.write_bytes(b"[.shellclassinfo]")
    item = _item(ini)
    logs: list[str] = []
    result = run_pipeline([item], Settings(), log_cb=logs.append)
    assert result.total == 0 and result.success == 0
    assert item.status is ItemStatus.SKIPPED
    assert any("non-media" in line for line in logs)


def test_cancel_before_start_marks_everything(tmp_path):
    img = _solid_png(tmp_path / "a.png")
    vid = tmp_path / "b.mp4"
    vid.write_bytes(b"v" * 100)
    img_before = img.read_bytes()
    event = threading.Event()
    event.set()
    result = run_pipeline([_item(img), _item(vid)], Settings(),
                          cancel_event=event)
    assert result.cancelled == 2 and result.success == 0
    assert img.read_bytes() == img_before             # untouched
    assert list(tmp_path.glob("*_tmp*")) == []


def test_progress_ticks_and_totals(tmp_path):
    a = _solid_png(tmp_path / "a.png")
    b = _solid_png(tmp_path / "b.png")
    ticks: list[tuple[int, int]] = []
    run_pipeline([_item(a), _item(b)], Settings(skip_larger=False),
                 progress_cb=lambda d, t: ticks.append((d, t)))
    assert sorted(ticks) == [(1, 2), (2, 2)]


def test_image_failure_cleans_tmp(tmp_path, monkeypatch):
    src = _solid_png(tmp_path / "a.png")
    before = src.read_bytes()

    def boom(*_a, **_k):
        raise McError("simulated pillow failure")

    monkeypatch.setattr(pipeline_mod, "compress_image", boom)
    logs: list[str] = []
    result = run_pipeline([_item(src)], Settings(), log_cb=logs.append)
    assert result.failed == 1 and result.success == 0
    assert result.failed_files == [str(src.resolve())]
    assert src.read_bytes() == before
    assert list(tmp_path.glob("*_tmp*")) == []
    assert any("simulated pillow failure" in line for line in logs)


# -- video pipeline (fake ffmpeg boundary) --------------------------------------

def test_video_end_to_end_fake_ffmpeg(tmp_path, video_env):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 1000)
    capture: list = []
    video_env["set_runner"](_fake_runner(500, capture=capture))
    logs: list[str] = []
    result = run_pipeline([_item(src)], Settings(skip_larger=False),
                          log_cb=logs.append)
    assert result.success == 1
    assert result.saved_bytes == 500
    assert result.stats == [{"ext": "MP4", "action": "壓縮", "count": 1}]
    assert src.read_bytes() == b"z" * 500             # replaced in place
    assert list(tmp_path.glob("*_tmp*")) == []
    argv = capture[0]
    assert argv[0] == FAKE_FFMPEG                     # resolved path swapped in
    assert ["-c:v", "h264_nvenc"] == argv[argv.index("-c:v"):
                                          argv.index("-c:v") + 2]
    assert ["-rc", "vbr", "-cq", "23", "-b:v", "0"] == \
        argv[argv.index("-rc"):argv.index("-rc") + 6]


def test_video_container_change_refuses_existing_target(tmp_path, video_env):
    src = tmp_path / "clip.webm"
    src.write_bytes(b"v" * 1000)
    existing = tmp_path / "clip.mp4"
    existing.write_bytes(b"someone else's file")
    video_env["set_runner"](_fake_runner(400))
    logs: list[str] = []
    result = run_pipeline([_item(src)], Settings(skip_larger=False),
                          log_cb=logs.append)
    assert result.failed == 1 and result.success == 0
    assert src.read_bytes() == b"v" * 1000            # original intact
    assert existing.read_bytes() == b"someone else's file"
    assert list(tmp_path.glob("*_tmp*")) == []        # temp cleaned
    assert any("using MP4 for video or subtitle compatibility" in line
               for line in logs)


def test_video_skip_larger(tmp_path, video_env):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 1000)
    video_env["set_runner"](_fake_runner(2000))       # bigger output
    result = run_pipeline([_item(src)], Settings(skip_larger=True))
    assert result.skipped == 1
    assert src.read_bytes() == b"v" * 1000
    assert list(tmp_path.glob("*_tmp*")) == []


def test_video_transcode_error_fails_item(tmp_path, video_env):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 1000)
    video_env["set_runner"](_fake_runner(0,
                                         fail=TranscodeError("ffmpeg failed: boom")))
    result = run_pipeline([_item(src)], Settings())
    assert result.failed == 1
    assert list(tmp_path.glob("*_tmp*")) == []
    assert src.exists()


def test_video_percent_mode_uses_target_bitrate(tmp_path, video_env, monkeypatch):
    # v2 bug fix flows through the pipeline: percent mode must produce a
    # real bitrate argv (-b:v), not CRF.
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 1000)
    monkeypatch.setattr(pipeline_mod, "probe", lambda path, timeout=120:
                        MediaInfo(audio_codec="aac", video_bitrate_bps=8_000_000))
    capture: list = []
    video_env["set_runner"](_fake_runner(500, capture=capture))
    run_pipeline([_item(src)],
                 Settings(mode="percent", target_percent=50,
                          skip_larger=False))
    argv = capture[0]
    assert ["-b:v", "4000k"] == argv[argv.index("-b:v"):
                                     argv.index("-b:v") + 2]
    assert "-crf" not in argv
