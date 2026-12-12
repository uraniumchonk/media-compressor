"""Hostile-environment regression tests: nothing here may eat files.

Every scenario asserts the data-loss contract from the other side:
corrupt/planted/unwritable/deleted-mid-flight inputs must fail the item
cleanly (typed error, logged, temp cleaned) and NEVER destroy, swallow or
corrupt another file. Run with real ffmpeg when present; the video tests
use libx264 so no GPU is assumed.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image

from mc.models import ItemStatus, Settings
from mc.pipeline import delete_backups, run_pipeline, verify_files
from mc.probe import find_ffmpeg
from mc.safety import backup_file
from mc.scanner import scan

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")

REPO_ROOT = Path(__file__).resolve().parents[1]


def hostile_settings(**kw) -> Settings:
    """CPU encoder, ultrafast, forced replace: deterministic + GPU-free."""
    base = dict(video_codec="libx264", encoder_preset="ultrafast",
                skip_larger=False)
    base.update(kw)
    return Settings(**base)


def make_clip(path: Path, seconds: float = 1.0) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi",
         "-i", f"testsrc2=size=320x240:rate=10:duration={seconds}",
         "-f", "lavfi", "-i", "sine=frequency=440:duration="
                f"{seconds}",
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
         str(path)],
        check=True, capture_output=True)
    return path


def make_png(path: Path, size=(64, 64), optimize=True) -> Path:
    img = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    img.save(path, optimize=optimize)
    return path


@pytest.fixture(scope="module")
def clip_src(tmp_path_factory) -> Path:
    return make_clip(tmp_path_factory.mktemp("src") / "clip_src.mp4")


@pytest.fixture(scope="module")
def png_src(tmp_path_factory) -> Path:
    return make_png(tmp_path_factory.mktemp("src") / "png_src.png")


def no_tmp_files(directory: Path) -> list[Path]:
    return [p for p in directory.rglob("*") if "_tmp" in p.name]


def statuses(items) -> dict[str, ItemStatus]:
    return {i.path.name: i.status for i in items}


# -- 1. corrupt / empty / garbage inputs -----------------------------------------

@needs_ffmpeg
def test_corrupt_and_empty_fail_cleanly_others_survive(tmp_path, clip_src,
                                                       png_src):
    good_v = tmp_path / "good.mp4"
    shutil.copy2(clip_src, good_v)
    good_i = make_png(tmp_path / "good.png")
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    garbage = tmp_path / "garbage.mp4"
    garbage.write_bytes(os.urandom(4096))
    garbage_png = tmp_path / "garbage.png"
    garbage_png.write_bytes(os.urandom(512))

    items = scan(tmp_path)
    result = run_pipeline(items, hostile_settings())

    st = statuses(items)
    assert st["good.mp4"] is ItemStatus.DONE
    assert st["good.png"] is ItemStatus.DONE
    for bad in ("empty.mp4", "garbage.mp4", "garbage.png"):
        assert st[bad] is ItemStatus.FAILED
        item = next(i for i in items if i.path.name == bad)
        assert item.error, "failed item must carry a reason"
    # corrupt inputs are left exactly as they were; nothing eaten
    assert empty.stat().st_size == 0
    assert garbage.stat().st_size == 4096
    assert garbage_png.stat().st_size == 512
    assert good_v.exists() and good_i.exists()
    assert no_tmp_files(tmp_path) == []


# -- 2. directory disguised as media ---------------------------------------------

@needs_ffmpeg
def test_directory_named_like_media_is_ignored(tmp_path, png_src):
    fake = tmp_path / "movie.mp4"          # a DIRECTORY, not a file
    fake.mkdir()
    (fake / "junk.bin").write_bytes(b"x" * 16)
    good = make_png(tmp_path / "good.png")

    items = scan(tmp_path)
    # the directory itself never becomes an item; its non-media contents
    # are scanned (by design) and skipped by the pipeline as non-media
    assert sorted(i.path.name for i in items) == ["good.png", "junk.bin"]
    result = run_pipeline(items, hostile_settings())
    assert result.success == 1
    assert statuses(items)["junk.bin"] is ItemStatus.SKIPPED
    assert good.exists()
    junk = fake / "junk.bin"
    assert junk.exists() and junk.stat().st_size == 16   # untouched
    assert no_tmp_files(tmp_path) == []


# -- 3. symlinks: dirs not followed; link files resolve to target (v1 parity) --------

@needs_ffmpeg
def test_symlink_dir_not_followed_link_file_resolved_to_target(tmp_path,
                                                               clip_src):
    outside = tmp_path / "outside"
    outside.mkdir()
    target = shutil.copy2(clip_src, outside / "real.mp4")

    folder = tmp_path / "folder"
    folder.mkdir()
    make_png(folder / "media.png")
    os.symlink(target, folder / "link.mp4")     # symlinked FILE
    os.symlink(outside, folder / "alink")       # symlinked DIR

    items = scan(folder)
    # make_item resolves paths (v1 parity): the link becomes its TARGET;
    # symlinked directories are never walked (os.walk followlinks=False)
    assert sorted(str(i.path) for i in items) == sorted(
        str(p) for p in (outside / "real.mp4", folder / "media.png"))

    run_pipeline(items, hostile_settings())
    # the target was compressed in place — the tool's job, but note it
    # may live OUTSIDE the dropped folder (v1 behaviour, documented)
    assert target.exists() and target.stat().st_size > 0
    assert (folder / "link.mp4").resolve() == target   # link still valid
    probe = subprocess.run(["ffprobe", "-v", "error", str(target)],
                           capture_output=True)
    assert probe.returncode == 0                # result is a valid file
    assert no_tmp_files(tmp_path) == []
    assert no_tmp_files(outside) == []


# -- 4. hardlinks: both names survive ----------------------------------------------

@needs_ffmpeg
def test_hardlink_pair_both_survive(tmp_path, clip_src):
    a = tmp_path / "a.mp4"
    shutil.copy2(clip_src, a)
    b = tmp_path / "b.mp4"
    os.link(a, b)                               # same inode

    items = scan(tmp_path)
    assert len(items) == 2
    run_pipeline(items, hostile_settings())
    st = statuses(items)
    assert st["a.mp4"] is ItemStatus.DONE
    assert st["b.mp4"] is ItemStatus.DONE       # old inode still valid
    assert a.exists() and b.exists()
    assert a.stat().st_ino != b.stat().st_ino   # both became new files
    assert no_tmp_files(tmp_path) == []


# -- 5. template collision: second writer refused, never overwrites ----------------

@needs_ffmpeg
def test_template_collision_never_overwrites(tmp_path, clip_src):
    a = tmp_path / "a.mp4"
    shutil.copy2(clip_src, a)
    b = tmp_path / "b.mp4"
    shutil.copy2(clip_src, b)
    original_size = a.stat().st_size

    items = scan(tmp_path)
    result = run_pipeline(items,
                          hostile_settings(output_template="same.{ext}"))

    assert result.success == 1 and result.failed == 1
    same = tmp_path / "same.mp4"
    assert same.exists() and same.stat().st_size > 0
    # exactly one source name vanished (the winner's — same.mp4 replaced
    # it); the loser's original is fully intact at its original size
    vanished = [p for p in (a, b) if not p.exists()]
    kept = [p for p in (a, b) if p.exists()]
    assert len(vanished) == 1 and len(kept) == 1
    assert kept[0].stat().st_size == original_size
    # same.mp4 is a valid, playable file
    probe = subprocess.run(["ffprobe", "-v", "error", str(same)],
                           capture_output=True)
    assert probe.returncode == 0
    assert no_tmp_files(tmp_path) == []


# -- 6. template escape: refused per item, nothing written outside ------------------

def test_template_escape_blocked(tmp_path, png_src):
    good = tmp_path / "good.png"
    shutil.copy2(png_src, good)

    items = scan(tmp_path)
    result = run_pipeline(items,
                          hostile_settings(output_template="../evil.{ext}"))
    assert result.failed == 1
    item = items[0]
    assert "escapes" in (item.error or "")
    assert good.exists() and good.stat().st_size > 0
    assert not (tmp_path / "evil.png").exists()
    assert not (tmp_path.parent / "evil.png").exists()
    assert no_tmp_files(tmp_path) == []


# -- 7. unwritable directory: clean failure, original intact -----------------------

def test_readonly_dir_fails_cleanly(tmp_path, png_src):
    sub = tmp_path / "locked"
    sub.mkdir()
    good = make_png(sub / "good.png")
    before = good.stat().st_size

    items = scan(tmp_path)                    # scanned while writable
    sub.chmod(0o555)                          # ...then locked
    try:
        result = run_pipeline(items, hostile_settings())
        assert result.failed == 1
        assert statuses(items)["good.png"] is ItemStatus.FAILED
    finally:
        sub.chmod(0o755)
    assert good.stat().st_size == before      # original untouched
    assert no_tmp_files(tmp_path) == []


# -- 8. file deleted between scan and run -------------------------------------------

@needs_ffmpeg
def test_file_deleted_midflight_fails_cleanly(tmp_path, clip_src, png_src):
    gone = tmp_path / "gone.mp4"
    shutil.copy2(clip_src, gone)
    survivor = make_png(tmp_path / "survivor.png")

    items = scan(tmp_path)
    gone.unlink()                             # deleted after the scan
    result = run_pipeline(items, hostile_settings())

    assert result.failed == 1 and result.success == 1
    assert statuses(items)["gone.mp4"] is ItemStatus.FAILED
    assert survivor.exists()
    assert no_tmp_files(tmp_path) == []


# -- 9. cancel mid-run: no temps, no losses ------------------------------------------

def test_cancel_midrun_no_tmp_no_loss(tmp_path, png_src):
    files = [make_png(tmp_path / f"p{i:02d}.png", size=(32, 32))
             for i in range(30)]
    before = {p: p.stat().st_size for p in files}

    cancel = threading.Event()
    items = scan(tmp_path)

    def on_progress(done, total):
        if done >= 1:
            cancel.set()

    # single worker + event set on the first completion => deterministic:
    # exactly one finishes, the rest are cancelled at entry.
    result = run_pipeline(items,
                          hostile_settings(image_workers=1, image_out="keep"),
                          progress_cb=on_progress, cancel_event=cancel)

    assert result.success + result.cancelled + result.failed == 30
    assert result.cancelled >= 25
    for p, size in before.items():
        assert p.exists(), f"{p.name} vanished"   # every name still there
    assert no_tmp_files(tmp_path) == []
    v = verify_files(items)
    assert v.ok


# -- 10. backup target sabotaged: fails closed, original intact ----------------------

def test_backup_as_file_fails_closed(tmp_path, png_src):
    good = tmp_path / "good.png"
    shutil.copy2(png_src, good)
    before = good.stat().st_size
    (tmp_path / "__backup__").write_bytes(b"not a dir")   # sabotage

    items = scan(tmp_path)
    result = run_pipeline(items, hostile_settings(backup=True))

    assert result.failed == 1
    assert statuses(items)["good.png"] is ItemStatus.FAILED
    assert good.stat().st_size == before        # never replaced
    assert no_tmp_files(tmp_path) == []


# -- 11. planted __backup__ symlink: unlinked, never followed ------------------------

def test_delete_backups_survives_planted_symlink(tmp_path, png_src):
    good = tmp_path / "good.png"
    shutil.copy2(png_src, good)
    backup_file(good)                           # creates real __backup__
    shutil.rmtree(tmp_path / "__backup__")

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "precious.bin").write_bytes(b"keep me")
    os.symlink(elsewhere, tmp_path / "__backup__")   # plant the trap

    items = scan(tmp_path)
    delete_backups(items)                       # must not raise
    assert not (tmp_path / "__backup__").exists() or \
        not (tmp_path / "__backup__").is_symlink()
    assert (elsewhere / "precious.bin").read_bytes() == b"keep me"


# -- 12. double run (user double-clicks Compress) ------------------------------------

@needs_ffmpeg
def test_second_run_is_safe(tmp_path, clip_src, png_src):
    shutil.copy2(clip_src, tmp_path / "clip.mp4")
    make_png(tmp_path / "pic.png")

    first = run_pipeline(scan(tmp_path), hostile_settings())
    assert first.success == 2

    items2 = scan(tmp_path)                     # rescan like the GUI does
    second = run_pipeline(items2, hostile_settings())
    assert second.success == 2 and second.failed == 0
    assert len(list(tmp_path.iterdir())) == 2   # no duplicate files
    assert no_tmp_files(tmp_path) == []
    probe = subprocess.run(["ffprobe", "-v", "error",
                            str(tmp_path / "clip.mp4")], capture_output=True)
    assert probe.returncode == 0


# -- 13. CLI hostile inputs: typed errors, exit codes --------------------------------

def _run_cli(*args):
    return subprocess.run([sys.executable, "-m", "mc", *args],
                          cwd=str(REPO_ROOT), capture_output=True, text=True)


def test_cli_nonexistent_path(tmp_path):
    r = _run_cli("scan", str(tmp_path / "nope"))
    assert r.returncode == 2
    assert "does not exist" in r.stderr


def test_cli_plan_on_image(png_src):
    r = _run_cli("plan", str(png_src))
    assert r.returncode == 2
    assert "not a video" in r.stderr


def test_cli_broken_config(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    r = _run_cli("compress", str(tmp_path), "--config", str(bad))
    assert r.returncode == 2

    outofrange = tmp_path / "oor.json"
    outofrange.write_text('{"video_workers": 0}', encoding="utf-8")
    r = _run_cli("compress", str(tmp_path), "--config", str(outofrange))
    assert r.returncode == 2
    assert "video_workers" in r.stderr


@needs_ffmpeg
def test_cli_all_files_corrupt_exit_1(tmp_path):
    (tmp_path / "bad.mp4").write_bytes(os.urandom(2048))
    r = _run_cli("compress", str(tmp_path))
    assert r.returncode == 1                    # per-file failure
    assert "失敗: 1" in r.stdout
    assert no_tmp_files(tmp_path) == []


# -- 14. unicode / spaces / uppercase extensions -------------------------------------

@needs_ffmpeg
def test_unicode_space_uppercase_names(tmp_path, clip_src, png_src):
    cjk = tmp_path / "動畫 圖🐱.png"
    shutil.copy2(png_src, cjk)
    upper = tmp_path / "café clip.MP4"
    shutil.copy2(clip_src, upper)

    items = scan(tmp_path)
    assert len(items) == 2
    result = run_pipeline(items, hostile_settings())

    assert result.success == 2 and result.failed == 0
    assert cjk.exists()
    assert upper.exists()                       # in-place, name preserved
    assert no_tmp_files(tmp_path) == []
