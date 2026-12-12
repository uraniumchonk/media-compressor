"""CLI: subcommands, exit codes, dry-run, config round-trip."""
from __future__ import annotations

import json
import os
from pathlib import Path

import PIL.Image
import pytest

from mc import cli
from mc.cli import main
from mc.models import MediaInfo


def _noisy_png(path: Path, size=(96, 96)) -> Path:
    img = PIL.Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    img.save(path)
    return path


# -- config ----------------------------------------------------------------------

def test_config_dump_is_valid_settings_json(capsys):
    assert main(["config"]) == 0
    data = json.loads(capsys.readouterr().out)
    from mc.models import Settings
    from dataclasses import fields
    assert set(data) == {f.name for f in fields(Settings)}
    assert Settings.from_dict(data) == Settings()   # round-trip


def test_config_save_writes_file(tmp_path, capsys):
    target = tmp_path / "cfg.json"
    assert main(["config", "--save", str(target)]) == 0
    assert json.loads(target.read_text(encoding="utf-8"))["quality"] == \
        "balanced"


def test_config_normalizes_existing(tmp_path, capsys):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"quality": "smallest"}), encoding="utf-8")
    assert main(["config", "--config", str(cfg)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["quality"] == "smallest"


def test_config_unknown_key_exit2(tmp_path, capsys):
    cfg = tmp_path / "bad.json"
    cfg.write_text(json.dumps({"nope": 1}), encoding="utf-8")
    assert main(["config", "--config", str(cfg)]) == 2
    assert "unknown settings keys" in capsys.readouterr().err


# -- scan ------------------------------------------------------------------------

def test_scan_lists_every_kind(tmp_path, capsys):
    _noisy_png(tmp_path / "a.png", size=(8, 8))
    (tmp_path / "v.mp4").write_bytes(b"x")
    (tmp_path / "d.ini").write_bytes(b"y")
    assert main(["scan", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "a.png" in out and "v.mp4" in out and "d.ini" in out
    assert "image" in out and "video" in out and "unknown" in out
    assert "-- 3 files" in out


def test_scan_no_recursive(tmp_path, capsys):
    _noisy_png(tmp_path / "a.png", size=(8, 8))
    (tmp_path / "sub").mkdir()
    _noisy_png(tmp_path / "sub" / "b.png", size=(8, 8))
    assert main(["scan", str(tmp_path), "--no-recursive"]) == 0
    out = capsys.readouterr().out
    assert "a.png" in out and "b.png" not in out


def test_scan_missing_path_exit2(tmp_path, capsys):
    assert main(["scan", str(tmp_path / "nope")]) == 2
    assert "does not exist" in capsys.readouterr().err


# -- dry-run -----------------------------------------------------------------------

def test_compress_dry_run_image_changes_nothing(tmp_path, capsys):
    src = _noisy_png(tmp_path / "photo.png", size=(16, 16))
    before = src.read_bytes()
    assert main(["compress", str(src), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[image]" in out and "format: keep" in out
    assert src.read_bytes() == before
    assert list(tmp_path.glob("*_tmp*")) == []


def test_compress_dry_run_video_prints_argv(tmp_path, capsys, monkeypatch):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 100)
    monkeypatch.setattr(cli, "probe",
                        lambda path, timeout=120: MediaInfo(audio_codec="aac"))
    assert main(["compress", str(src), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "h264_nvenc" in out
    assert "rate: crf" in out and "crf: 23" in out
    assert "-movflags +faststart" in out          # shlex-joined argv
    assert src.read_bytes() == b"v" * 100
    assert list(tmp_path.glob("*_tmp*")) == []    # nothing created


def test_plan_subcommand(tmp_path, capsys, monkeypatch):
    src = tmp_path / "clip.mkv"
    src.write_bytes(b"v" * 100)
    monkeypatch.setattr(cli, "probe",
                        lambda path, timeout=120: MediaInfo(audio_codec="aac"))
    assert main(["plan", str(src)]) == 0
    assert "h264_nvenc" in capsys.readouterr().out


def test_plan_rejects_non_video(tmp_path, capsys):
    src = _noisy_png(tmp_path / "a.png", size=(8, 8))
    assert main(["plan", str(src)]) == 2
    assert "not a video" in capsys.readouterr().err


# -- real compress run --------------------------------------------------------------

def test_compress_real_image_run(tmp_path, capsys):
    src = _noisy_png(tmp_path / "photo.png")
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"image_out": "jpg", "image_quality": 10,
                               "skip_larger": False}), encoding="utf-8")
    assert main(["compress", str(src), "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "photo.jpg").exists()
    assert not src.exists()
    assert "成功: 1" in out
    assert "檔案驗證: 1/1" in out


def test_compress_load_filter_excludes_video(tmp_path, capsys):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 100)
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"include_video": False}), encoding="utf-8")
    assert main(["compress", str(src), "--config", str(cfg)]) == 0
    assert "no media files" in capsys.readouterr().out


def test_compress_backup_flag(tmp_path, capsys):
    src = _noisy_png(tmp_path / "photo.png", size=(16, 16))
    assert main(["compress", str(src), "--dry-run", "--backup"]) == 0
    # --backup only overrides settings; dry-run must still change nothing.
    assert list(tmp_path.iterdir()) == [src]


# -- test-levels --------------------------------------------------------------------

def test_test_levels_image_real(tmp_path, capsys):
    src = _noisy_png(tmp_path / "photo.png", size=(32, 32))
    assert main(["test-levels", str(src)]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "__test_output__" / "test_Q30.jpg").exists()
    assert "levels succeeded" in out


def test_test_levels_custom_out(tmp_path, capsys):
    src = _noisy_png(tmp_path / "photo.png", size=(32, 32))
    outdir = tmp_path / "custom"
    assert main(["test-levels", str(src), "--out", str(outdir)]) == 0
    assert (outdir / "test_Q95.jpg").exists()


def test_test_levels_rejects_non_media(tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_text("x")
    assert main(["test-levels", str(src)]) == 2
    assert "not a media file" in capsys.readouterr().err
