"""Tests for src.gui.main_window and src.app."""
import os
import subprocess
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QMessageBox, QPushButton, QScrollArea

from src.models import FileItem


@pytest.fixture(scope="module")
def app():
    from src.app import create_app
    return create_app()


@pytest.fixture
def window(app):
    from src.gui.main_window import MainWindow
    win = MainWindow()
    yield win
    win.close()
    win.deleteLater()


def _find_compress_button(win) -> QPushButton:
    for b in win.findChildren(QPushButton):
        if "Compress" in b.text():
            return b
    raise AssertionError("no Compress button found")


def test_window_creates(window):
    assert window is not None
    assert "Media Compressor" in window.windowTitle()


def test_drop_area_exists(window):
    frames = [
        f for f in window.findChildren(QFrame)
        if f is not window and f.acceptDrops()
    ]
    assert frames, "no drop-accepting QFrame found"


def test_compress_button_disabled_initially(window):
    assert not _find_compress_button(window).isEnabled()


def test_files_loaded_enables_button(window):
    window._on_files_loaded([
        FileItem(path=Path("a.mp4"), kind="video", size=1234),
    ])
    assert _find_compress_button(window).isEnabled()


def test_no_files_keeps_disabled(window):
    window._on_files_loaded([])
    assert not _find_compress_button(window).isEnabled()


def _button_by_text(win, text: str):
    for b in win.findChildren(QPushButton):
        if b.text() == text:
            return b
    raise AssertionError(f"no button with text {text!r} found")


def _window_coords(win, btn):
    """Button top-left in window coordinates (geometry() is parent-relative)."""
    return btn.mapTo(win, btn.pos())


def test_action_bar_buttons_visible(window, app):
    """All three action buttons must be visible at a normal window size.

    Regression: the old layout let the tall settings form push the button
    row off-screen (buttons 'disappeared' once compression started).
    """
    window.resize(900, 640)
    window.show()
    app.processEvents()
    for name in ("Compress", "Test levels", "Cancel"):
        btn = _button_by_text(window, name)
        assert btn.height() > 0, f"{name} button squashed to 0px"
        top = _window_coords(window, btn)
        assert 0 <= top.y() and top.y() + btn.height() <= window.height(), (
            f"{name} button outside the visible window area "
            f"(top={top.y()}, bottom={top.y() + btn.height()}, "
            f"window={window.height()})"
        )


def test_settings_panel_is_scrollable(window):
    """The settings form must live in a scroll area so it can never force
    the window (and its bottom controls) off-screen."""
    from PySide6.QtWidgets import QScrollArea
    scrolls = window.findChildren(QScrollArea)
    assert any(s.widget() is window.settings_panel for s in scrolls), (
        "settings panel is not wrapped in a QScrollArea"
    )


def test_window_min_height_reasonable(window):
    """The window's minimum height must fit on a normal screen (< 700px)."""
    assert window.minimumSizeHint().height() < 700


def test_buttons_visible_after_run_start(window, app):
    """Buttons must stay visible while a run is in progress (the state
    _on_compress sets: Compress/Test disabled, Cancel enabled)."""
    window._on_files_loaded([
        FileItem(path=Path("a.mp4"), kind="video", size=1234),
    ])
    window.compress_button.setEnabled(False)
    window.test_button.setEnabled(False)
    window.cancel_button.setEnabled(True)
    window.resize(900, 640)
    window.show()
    app.processEvents()
    for name in ("Compress", "Test levels", "Cancel"):
        btn = _button_by_text(window, name)
        assert btn.height() > 0, f"{name} button squashed to 0px"
        top = _window_coords(window, btn)
        assert top.y() + btn.height() <= window.height(), (
            f"{name} button below the visible window area "
            f"(bottom={top.y() + btn.height()}, window={window.height()})"
        )


def test_main_window_can_shrink_with_a_populated_list_and_visible_settings(window, app):
    window._on_files_loaded([
        FileItem(Path(f"clip-{index}.mp4"), "video", 100) for index in range(150)
    ])
    window.settings_panel.mode_combo.setCurrentIndex(1)
    window.status_label.setText("Processing: " + "clip_" * 80 + ".mp4")
    window.resize(900, 640)
    window.show()
    app.processEvents()

    assert window.size().toTuple() == (900, 640)
    assert window.file_table.verticalScrollBar().maximum() > 0
    settings_scroll = window.findChild(QScrollArea)
    assert settings_scroll.widget() is window.settings_panel
    settings_scroll.ensureWidgetVisible(window.settings_panel.ext_filter_edit)
    assert settings_scroll.verticalScrollBar().value() > 0


def test_compression_status_refreshes_while_file_is_running(window, tmp_path, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    source = tmp_path / "photo.jpg"
    source.write_bytes(b"original")
    item = FileItem(path=source, kind="image", size=source.stat().st_size)

    def compress_image(src, dst, *args, **kwargs):
        started.set()
        if not release.wait(timeout=5):
            raise TimeoutError("test did not release the worker")
        dst.write_bytes(b"new")

    monkeypatch.setattr("src.gui.main_window.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("src.pipeline.compress_image", compress_image)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    window._on_files_loaded([item])
    assert window._status_timer.interval() == 10_000
    window._status_timer.setInterval(10)
    window._on_compress()
    try:
        assert started.wait(timeout=3)
        QTest.qWait(100)
        assert "處理中：photo.jpg" in window.status_label.text()
        assert window.file_table.item(0, 3).text() == "processing"
        assert window.progress_bar.value() == 0
        window._on_cancel()
        QTest.qWait(50)
        assert "取消中" in window.status_label.text()
    finally:
        release.set()
        deadline = time.monotonic() + 5
        while window._status_timer.isActive() and time.monotonic() < deadline:
            QTest.qWait(10)
            time.sleep(0.01)
    assert not window._status_timer.isActive()
    assert window.progress_bar.value() == 1
    assert window.file_table.item(0, 3).text() == "done"
    assert "成功: 1" in window.status_label.text()


def test_video_levels_limit_sample_and_recover_after_failed_level(window, tmp_path, monkeypatch):
    source = tmp_path / "long.mp4"
    source.write_bytes(b"original")
    commands = []

    def run(cmd, **kwargs):
        commands.append(cmd)
        Path(cmd[-1]).write_bytes(b"sample")
        return subprocess.CompletedProcess(cmd, int(len(commands) == 1), stderr=b"test failure")

    monkeypatch.setattr("src.gui.main_window.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("src.test_worker.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("src.test_worker.probe", lambda path: {
        "duration": "300", "audio_codec": "aac", "interlaced": False,
    })
    monkeypatch.setattr("src.test_worker.VIDEO_LEVELS", [("CRF 23", "crf", 23, None)])
    monkeypatch.setattr("src.test_worker.subprocess.run", run)
    window._on_files_loaded([FileItem(source, "video", 8)])
    window.settings_panel.custom_crf_check.setChecked(True)
    window.settings_panel.custom_crf_spin.setValue(22)
    window._on_test()
    worker = window._test_worker
    assert worker.wait(5000)
    QTest.qWait(20)

    assert len(commands) == 2
    for cmd in commands:
        assert float(cmd[cmd.index("-ss") + 1]) == 120
        assert float(cmd[cmd.index("-t") + 1]) == 60
    assert commands[0][commands[0].index("-cq") + 1] == "22"
    assert list((tmp_path / "__test_output__").iterdir()) == [tmp_path / "__test_output__" / "test_CRF_23.mp4"]
    assert "FAILED" in window.log_view.toPlainText()
    assert "Full video estimate" in window.log_view.toPlainText()
    assert window._test_worker is None
    assert window.test_button.isEnabled() and window.compress_button.isEnabled()
