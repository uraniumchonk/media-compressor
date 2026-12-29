"""Tests for src.pipeline.run_pipeline."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.models import FileItem, Settings
from src.pipeline import delete_backups, run_pipeline, verify_files


def _make_items(tmp_path: Path) -> list[FileItem]:
    """Create 2 video + 2 image items on disk."""
    items = []
    for name, kind in [("a.mp4", "video"), ("b.mp4", "video"),
                       ("c.png", "image"), ("d.png", "image")]:
        p = tmp_path / name
        p.write_bytes(b"x")
        items.append(FileItem(path=p, kind=kind, size=1))
    return items


def _settings(**kw) -> Settings:
    base = dict(video_codec="h264_nvenc", container="keep", quality="balanced",
                image_out="keep", image_quality=85,
                video_workers=2, image_workers=2, backup=False, recursive=True,
                skip_larger=False)
    base.update(kw)
    return Settings(**base)


def _mocks(tmp_path: Path, **mock_kw) -> dict:
    """Build the mock dict used to patch src.pipeline."""
    def _fake_compress_video(src, dst, *a, **k):
        dst.write_bytes(b"x" * 100)  # simulate compressed output

    def _fake_compress_image(src, dst, *a, **k):
        dst.write_bytes(b"x" * 100)  # simulate compressed output

    m = dict(
        find_ffmpeg=MagicMock(return_value="/usr/bin/ffmpeg"),
        probe=MagicMock(return_value={"audio_codec": "aac", "video_codec": "h264", "video_bitrate": 8_000_000}),
        compress_video=MagicMock(side_effect=_fake_compress_video),
        compress_image=MagicMock(side_effect=_fake_compress_image),
        backup_file=MagicMock(return_value=tmp_path / "backup" / "x.bak"),
        replace_inplace=MagicMock(side_effect=lambda tmp, dest, new_ext=None, new_name=None, **kw: dest),
    )
    m.update(mock_kw)
    return m


def test_all_success(tmp_path):
    items = _make_items(tmp_path)
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())
    assert result["success"] == 4
    assert result["failed"] == 0
    assert result["failed_files"] == []
    assert all(i.status == "done" for i in items)


@pytest.mark.parametrize("mode", ["bitrate", "percent"])
def test_bitrate_modes_send_calculated_kbps_to_encoder(tmp_path, mode):
    item = _make_items(tmp_path)[0]
    mocks = _mocks(tmp_path)
    settings = _settings(mode=mode, target_bitrate=0.48, target_percent=6)
    with patch.multiple("src.pipeline", **mocks):
        result = run_pipeline([item], settings, progress_cb=MagicMock(), log_cb=MagicMock())
    assert result["success"] == 1
    kwargs = mocks["compress_video"].call_args.kwargs
    assert kwargs["mode"] == "bitrate"
    assert kwargs["target_bitrate_k"] == 480


def test_single_failure(tmp_path):
    v_ok = tmp_path / "ok.mp4"; v_ok.write_bytes(b"x")
    v_bad = tmp_path / "bad.mp4"; v_bad.write_bytes(b"x")
    items = [FileItem(v_ok, "video", 1), FileItem(v_bad, "video", 1)]

    def _cv(src, dst, *a, **k):
        if src.name == "bad.mp4":
            raise RuntimeError("boom")
        dst.write_bytes(b"x" * 100)  # ok.mp4: simulate success

    m = _mocks(tmp_path, compress_video=MagicMock(side_effect=_cv))
    with patch.multiple("src.pipeline", **m):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())
    assert result["success"] == 1
    assert result["failed"] == 1
    assert result["failed_files"] == [str(v_bad)]
    assert items[0].status == "done"
    assert items[1].status == "failed"


def test_progress_called(tmp_path):
    items = _make_items(tmp_path)[:2]
    progress = MagicMock()
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        run_pipeline(items, _settings(), progress_cb=progress,
                     log_cb=MagicMock())
    assert progress.call_count == 2
    assert progress.call_args_list[-1].args == (2, 2)


def test_log_called(tmp_path):
    items = _make_items(tmp_path)[:2]
    log = MagicMock()
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        run_pipeline(items, _settings(), progress_cb=MagicMock(),
                     log_cb=log)
    assert log.call_count >= 2


def test_backup_called(tmp_path):
    items = _make_items(tmp_path)
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        run_pipeline(items, _settings(backup=True),
                     progress_cb=MagicMock(), log_cb=MagicMock())
    assert m["backup_file"].call_count == 4


def test_no_backup(tmp_path):
    items = _make_items(tmp_path)
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        run_pipeline(items, _settings(backup=False),
                     progress_cb=MagicMock(), log_cb=MagicMock())
    assert m["backup_file"].call_count == 0


def test_mixed_types(tmp_path):
    v = tmp_path / "a.mp4"; v.write_bytes(b"x")
    img = tmp_path / "c.png"; img.write_bytes(b"x")
    items = [FileItem(v, "video", 1), FileItem(img, "image", 1)]
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())
    assert result["success"] == 2
    assert m["compress_video"].call_count == 1
    assert m["compress_image"].call_count == 1


def test_stats_present(tmp_path):
    """Result should include a 'stats' list with per-format counts."""
    items = _make_items(tmp_path)
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())
    assert "stats" in result
    assert isinstance(result["stats"], list)
    # 2 mp4 + 2 png, all "keep" -> action "壓縮"
    stats = {(s["ext"], s["action"]): s["count"] for s in result["stats"]}
    assert stats.get(("MP4", "壓縮")) == 2
    assert stats.get(("PNG", "壓縮")) == 2


def test_stats_conversion(tmp_path):
    """Container change should show conversion in stats."""
    v = tmp_path / "a.mov"; v.write_bytes(b"x")
    items = [FileItem(v, "video", 1)]
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        result = run_pipeline(items, _settings(container="mp4"),
                              progress_cb=MagicMock(), log_cb=MagicMock())
    stats = {(s["ext"], s["action"]): s["count"] for s in result["stats"]}
    assert stats.get(("MOV", "壓縮並轉換為 MP4")) == 1


def test_cancel(tmp_path):
    """Setting the cancel event marks remaining items as cancelled."""
    import threading

    items = _make_items(tmp_path)
    cancel = threading.Event()
    cancel.set()  # cancel before start
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock(),
                              cancel_event=cancel)
    assert result["cancelled"] == 4
    assert result["success"] == 0
    assert all(i.status == "cancelled" for i in items)
    assert m["compress_video"].call_count == 0
    assert m["compress_image"].call_count == 0


def test_remove_metadata_passed(tmp_path):
    """settings.remove_metadata is forwarded to compress_image."""
    img = tmp_path / "c.png"; img.write_bytes(b"x")
    items = [FileItem(img, "image", 1)]
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        run_pipeline(items, _settings(remove_metadata=True),
                     progress_cb=MagicMock(), log_cb=MagicMock())
    assert m["compress_image"].call_args.kwargs.get("remove_metadata") is True


def test_saved_by_ext(tmp_path):
    """Result should include per-format savings (mp4 省多少 / png 省多少)."""
    # 2 影片（各 1000B 原檔，壓成 100B）+ 2 圖片（各 500B，壓成 50B）
    v1 = tmp_path / "a.mp4"; v1.write_bytes(b"x" * 1000)
    v2 = tmp_path / "b.mp4"; v2.write_bytes(b"x" * 1000)
    i1 = tmp_path / "c.png"; i1.write_bytes(b"x" * 500)
    i2 = tmp_path / "d.png"; i2.write_bytes(b"x" * 500)
    items = [FileItem(v1, "video", 1000), FileItem(v2, "video", 1000),
             FileItem(i1, "image", 500), FileItem(i2, "image", 500)]
    m = _mocks(tmp_path)  # mock 寫 100B 輸出
    with patch.multiple("src.pipeline", **m):
        result = run_pipeline(items, _settings(),
                              progress_cb=MagicMock(), log_cb=MagicMock())
    by_ext = {s["ext"]: s["saved"] for s in result["saved_by_ext"]}
    # 每個影片省 900B → MP4 共 1800B；每個圖片省 400B → PNG 共 800B
    assert by_ext["MP4"] == 1800
    assert by_ext["PNG"] == 800
    assert result["saved_bytes"] == 2600


# -- output template ----------------------------------------------------------

def _fake_replace(tmp, dest, new_ext=None, new_name=None, **kwargs):
    """A replace_inplace mock that actually moves the file, so item.path
    updates are observable."""
    if new_name is not None:
        dest.rename(dest.parent / new_name)
        return dest.parent / new_name
    if new_ext is not None:
        dest.rename(dest.with_suffix(new_ext))
        return dest.with_suffix(new_ext)
    return dest


def test_output_template_applied(tmp_path):
    """output_template renames the output via {stem}/{ext} placeholders."""
    v = tmp_path / "a.mp4"; v.write_bytes(b"x")
    img = tmp_path / "c.png"; img.write_bytes(b"x")
    items = [FileItem(v, "video", 1), FileItem(img, "image", 1)]
    m = _mocks(tmp_path)
    m["replace_inplace"] = MagicMock(side_effect=_fake_replace)
    with patch.multiple("src.pipeline", **m):
        run_pipeline(items, _settings(output_template="{stem}_small.{ext}"),
                     progress_cb=MagicMock(), log_cb=MagicMock())
    assert items[0].path == tmp_path / "a_small.mp4"
    assert items[1].path == tmp_path / "c_small.png"
    assert (tmp_path / "a_small.mp4").exists()
    assert (tmp_path / "c_small.png").exists()


def test_output_template_empty_keeps_name(tmp_path):
    v = tmp_path / "a.mov"; v.write_bytes(b"x")
    items = [FileItem(v, "video", 1)]
    m = _mocks(tmp_path)
    m["replace_inplace"] = MagicMock(side_effect=_fake_replace)
    with patch.multiple("src.pipeline", **m):
        run_pipeline(items, _settings(container="mp4"),
                     progress_cb=MagicMock(), log_cb=MagicMock())
    # No template: default naming (stem + new extension)
    assert items[0].path == tmp_path / "a.mp4"


# -- custom CRF ---------------------------------------------------------------

def test_custom_crf_overrides_preset(tmp_path):
    v = tmp_path / "a.mp4"; v.write_bytes(b"x")
    items = [FileItem(v, "video", 1)]
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        run_pipeline(items, _settings(custom_crf_enabled=True, custom_crf=31),
                     progress_cb=MagicMock(), log_cb=MagicMock())
    assert m["compress_video"].call_args.args[5] == 31  # crf position


def test_custom_crf_disabled_uses_preset(tmp_path):
    v = tmp_path / "a.mp4"; v.write_bytes(b"x")
    items = [FileItem(v, "video", 1)]
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        # balanced preset for h264_nvenc -> codec_key "h264" -> crf 23
        run_pipeline(items, _settings(custom_crf_enabled=False, custom_crf=31),
                     progress_cb=MagicMock(), log_cb=MagicMock())
    assert m["compress_video"].call_args.args[5] == 23


# -- verify_files / delete_backups --------------------------------------------

def test_verify_files_all_present(tmp_path):
    a = tmp_path / "a.mp4"; a.write_bytes(b"x")
    b = tmp_path / "b.png"; b.write_bytes(b"x")
    items = [FileItem(a, "video", 1), FileItem(b, "image", 1)]
    v = verify_files(items)
    assert v == {"start": 2, "end": 2, "missing": []}


def test_verify_files_missing(tmp_path):
    a = tmp_path / "a.mp4"; a.write_bytes(b"x")
    b = tmp_path / "b.png"  # never created
    items = [FileItem(a, "video", 1), FileItem(b, "image", 1)]
    v = verify_files(items)
    assert v["start"] == 2
    assert v["end"] == 1
    assert v["missing"] == [str(b)]


def test_delete_backups(tmp_path):
    a = tmp_path / "a.mp4"; a.write_bytes(b"x")
    b = tmp_path / "sub" / "b.png"; b.parent.mkdir()
    b.write_bytes(b"x")
    bak1 = tmp_path / "__backup__"; bak1.mkdir()
    (bak1 / "a.mp4").write_bytes(b"orig")
    bak2 = b.parent / "__backup__"; bak2.mkdir()
    (bak2 / "b.png").write_bytes(b"orig")
    items = [FileItem(a, "video", 1), FileItem(b, "image", 1)]

    deleted = delete_backups(items)

    assert sorted(p.name for p in deleted) == ["__backup__", "__backup__"]
    assert not bak1.exists()
    assert not bak2.exists()
    assert a.exists() and b.exists()  # originals untouched


def test_delete_backups_no_backup_dir(tmp_path):
    a = tmp_path / "a.mp4"; a.write_bytes(b"x")
    items = [FileItem(a, "video", 1)]
    assert delete_backups(items) == []
    assert a.exists()


def test_unknown_files_excluded_from_total(tmp_path):
    """Non-media files (e.g. desktop.ini) must not stall the progress bar.

    They are never processed and must not be counted in the progress total:
    1 video + 1 unknown -> progress reaches (1, 1), not (1, 2).
    """
    v = tmp_path / "a.mp4"; v.write_bytes(b"x")
    ini = tmp_path / "desktop.ini"; ini.write_bytes(b"[.ShellClassInfo]")
    items = [FileItem(v, "video", 1), FileItem(ini, "unknown", 20)]
    progress = MagicMock()
    log = MagicMock()
    m = _mocks(tmp_path)
    with patch.multiple("src.pipeline", **m):
        result = run_pipeline(items, _settings(),
                              progress_cb=progress, log_cb=log)
    assert progress.call_args_list[-1].args == (1, 1)
    assert result["success"] == 1
    assert result["skipped"] == 0  # non-media is logged, not counted
    assert items[0].status == "done"
    assert items[1].status == "skipped"
    assert any("non-media" in str(c) for c in log.call_args_list)
    assert m["compress_video"].call_count == 1


def test_forceful_cancel_kills_inflight(tmp_path):
    """Cancel must interrupt an in-flight file, not wait for it to finish.

    The mocked compress_video blocks until the cancel event is set, then
    raises CancelledError (like the real worker does after killing ffmpeg).
    The pipeline must return promptly with the item marked cancelled.
    """
    import threading
    import time

    from src.cancel import CancelledError

    v = tmp_path / "a.mp4"; v.write_bytes(b"x")
    items = [FileItem(v, "video", 1)]
    cancel = threading.Event()
    started = threading.Event()
    result_box: dict = {}

    def _slow_compress(src, dst, *a, **k):
        assert k['cancel_event'] is cancel
        dst.write_bytes(b'partial output')
        started.set()
        cancel.wait(timeout=10)
        raise CancelledError("cancelled")

    def _run():
        result_box["r"] = run_pipeline(
            items, _settings(video_workers=1),
            progress_cb=MagicMock(), log_cb=MagicMock(),
            cancel_event=cancel)

    m = _mocks(tmp_path, compress_video=MagicMock(side_effect=_slow_compress))
    with patch.multiple("src.pipeline", **m):
        t = threading.Thread(target=_run)
        t0 = time.monotonic()
        t.start()
        assert started.wait(timeout=5), "pipeline never started the file"
        time.sleep(0.2)  # let it enter the (blocking) compress call
        cancel.set()
        t.join(timeout=5)
        elapsed = time.monotonic() - t0
    assert not t.is_alive(), "pipeline did not return after cancel"
    assert elapsed < 5, f"cancel was not forceful: took {elapsed:.1f}s"
    r = result_box["r"]
    assert r["cancelled"] == 1
    assert r["failed"] == 0
    assert items[0].status == "cancelled"

    assert v.read_bytes() == b'x'
    assert list(tmp_path.iterdir()) == [v]
