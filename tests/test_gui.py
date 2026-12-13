"""GUI smoke tests (offscreen Qt). Skipped entirely when PySide6 absent."""
from __future__ import annotations

import os
import threading
import time

import pytest

pytest.importorskip("PySide6", reason="GUI tests need PySide6")

import PIL.Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mc.gui import main_window as mw  # noqa: E402
from mc.gui.app import create_app  # noqa: E402
from mc.gui.file_table import FileTable  # noqa: E402
from mc.gui.log_view import LogView  # noqa: E402
from mc.gui.main_window import MainWindow  # noqa: E402
from mc.gui.settings_panel import SettingsPanel  # noqa: E402
from mc.models import ItemStatus, MediaItem, MediaKind, Settings  # noqa: E402
from mc.scanner import make_item  # noqa: E402


# -- doubles / helpers -----------------------------------------------------------

class _FakeBox:
    """Records dialogs instead of showing them; exec() picks the first
    button (OK), mirroring the v1 verification-dialog flow."""

    class ButtonRole:
        AcceptRole = "accept"
        RejectRole = "reject"

    last_instances: list["_FakeBox"] = []

    def __init__(self, *args, **kwargs):
        self.title = ""
        self.text = ""
        self._buttons: list[str] = []
        self._clicked = None
        _FakeBox.last_instances.append(self)

    def setWindowTitle(self, title):
        self.title = title

    def setText(self, text):
        self.text = text

    def addButton(self, text, role):
        self._buttons.append(text)
        return text

    def exec(self):
        self._clicked = self._buttons[0] if self._buttons else None
        return 0

    def clickedButton(self):
        return self._clicked

    @staticmethod
    def _record(parent, title, text):
        box = _FakeBox(parent)
        box.title = title
        box.text = text
        return 0

    @staticmethod
    def information(parent, title, text):
        return _FakeBox._record(parent, title, text)

    @staticmethod
    def critical(parent, title, text):
        return _FakeBox._record(parent, title, text)

    @staticmethod
    def warning(parent, title, text):
        return _FakeBox._record(parent, title, text)


@pytest.fixture(scope="module")
def app():
    return create_app()


@pytest.fixture
def fake_boxes(monkeypatch):
    _FakeBox.last_instances = []
    monkeypatch.setattr(mw, "QMessageBox", _FakeBox)
    return _FakeBox


def _wait(predicate, timeout=30.0):
    """Pump the event loop until ``predicate()`` (queued signals land)."""
    application = QApplication.instance()
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        application.processEvents()
        time.sleep(0.005)
    assert predicate(), "GUI wait timed out"


def _noisy_png(path, size=(64, 64)):
    img = PIL.Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    img.save(path)
    return path


# -- widgets -----------------------------------------------------------------------

def test_layout_toolbar_stack_and_toggles(app, tmp_path):
    win = MainWindow()
    win.show()
    # empty state: the hero drop zone is the visible page
    assert win.stack.currentWidget() is win.drop_area
    assert win.file_table.isVisible() is False

    src = _noisy_png(tmp_path / "a.png", size=(8, 8))
    win._on_files_dropped([src])
    assert win.stack.currentWidget() is win.file_table
    assert win.file_table.isVisible()

    # drawer toggles collapse / expand
    win.log_toggle.setChecked(False)
    win.settings_toggle.setChecked(False)
    assert not win.log_view.isVisible()
    assert not win.settings_scroll.isVisible()
    win.log_toggle.setChecked(True)
    win.settings_toggle.setChecked(True)
    assert win.log_view.isVisible()
    assert win.settings_scroll.isVisible()
    # toolbar lives outside the splitters: buttons stay visible no matter
    # how tall the settings form is
    assert win.compress_button.isVisible()


def test_log_view_appends_and_trims(app):
    view = LogView()
    view.append_log("hello")
    view.append_log("world")
    assert view.blockCount() == 2
    assert "hello" in view.toPlainText()
    for i in range(1005):
        view.append_log(f"line {i}")
    assert view.blockCount() == LogView.MAX_BLOCKS


def test_file_table_roundtrip_and_selection(app, tmp_path):
    png = _noisy_png(tmp_path / "a.png", size=(8, 8))
    mp4 = tmp_path / "b.mp4"
    mp4.write_bytes(b"v" * 32)
    items = [make_item(png), make_item(mp4)]

    table = FileTable()
    table.set_items(items)
    assert table.rowCount() == 2
    assert table.item(0, 0).text() == "a.png"
    assert table.item(0, 1).text() == "image"
    assert table.item(1, 1).text() == "video"
    assert table.item(0, 3).text() == "pending"
    assert table.get_items() == items

    table.update_status(0, ItemStatus.DONE)
    assert table.item(0, 3).text() == "done"

    assert table.selected_item() is None
    table.selectRow(1)
    assert table.selected_item() is items[1]


def test_settings_panel_defaults_equal_settings(app):
    panel = SettingsPanel()
    assert panel.get_settings() == Settings()


def test_settings_panel_mode_visibility(app):
    panel = SettingsPanel()
    # crf: quality enabled, bitrate/percent spins hidden
    assert panel.quality_combo.isEnabled()
    assert panel.target_bitrate_spin.isHidden()
    assert panel.target_percent_spin.isHidden()

    panel.mode_combo.setCurrentIndex(1)   # bitrate
    assert not panel.target_bitrate_spin.isHidden()
    assert panel.target_percent_spin.isHidden()
    assert not panel.quality_combo.isEnabled()

    panel.mode_combo.setCurrentIndex(2)   # percent
    assert panel.target_bitrate_spin.isHidden()
    assert not panel.target_percent_spin.isHidden()
    assert not panel.quality_combo.isEnabled()


def test_settings_panel_roundtrip(app):
    panel = SettingsPanel()
    s = Settings(
        video_codec="libx265", container="mkv", quality="smallest",
        mode="percent", target_bitrate=12, target_percent=70,
        custom_crf_enabled=True, custom_crf=30, encoder_preset="slow",
        audio_bitrate=256, max_height=720, image_out="webp",
        image_quality=80, png_lossy=5, output_template="{stem}_x.{ext}",
        video_workers=2, image_workers=8, backup=True, recursive=False,
        skip_larger=False, remove_metadata=True, include_video=False,
        ext_filter=".png,.jpg",
    )
    panel.set_settings(s)
    assert panel.get_settings() == s


# -- main window --------------------------------------------------------------------

def test_main_window_load_and_filters(app, tmp_path, fake_boxes):
    png = _noisy_png(tmp_path / "a.png", size=(8, 8))
    mp4 = tmp_path / "b.mp4"
    mp4.write_bytes(b"v" * 32)
    ini = tmp_path / "d.ini"
    ini.write_bytes(b"[x]")

    window = MainWindow()
    window._on_files_dropped([png, mp4, ini])
    assert window.file_table.rowCount() == 3
    assert window.compress_button.isEnabled()
    assert "Loaded 3 files" in window.log_view.toPlainText()

    # load-time filter: videos off -> 2 rows (png + ini)
    window.settings_panel.include_video_check.setChecked(False)
    window._on_files_dropped([png, mp4, ini])
    kinds = [i.kind for i in window.file_table.get_items()]
    assert MediaKind.VIDEO not in kinds
    assert window.file_table.rowCount() == 2


def test_main_window_compress_image_flow(app, tmp_path, fake_boxes,
                                         monkeypatch):
    monkeypatch.setattr(mw, "find_ffmpeg", lambda: "/fake/ffmpeg")
    src = _noisy_png(tmp_path / "photo.png")
    window = MainWindow()
    window._on_files_dropped([src])
    window.settings_panel.image_out_combo.setCurrentIndex(2)  # JPG
    window.settings_panel.skip_larger_check.setChecked(False)

    window._on_compress()
    _wait(lambda: window._running_items is None)

    assert (tmp_path / "photo.jpg").exists()
    assert not src.exists()
    done_boxes = [b for b in fake_boxes.last_instances if b.title == "完成"]
    assert done_boxes, "completion dialog missing"
    assert "成功: 1" in done_boxes[0].text
    assert "壓縮並轉換為 JPG" in done_boxes[0].text
    assert window.compress_button.isEnabled()


def test_main_window_test_levels_uses_selection(app, tmp_path, fake_boxes):
    first = _noisy_png(tmp_path / "first.png", size=(8, 8))
    second = _noisy_png(tmp_path / "second.png", size=(8, 8))
    window = MainWindow()
    window._on_files_dropped([first, second])
    window.file_table.selectRow(1)          # v2: selection wins
    window._on_test()
    _wait(lambda: window._test_worker is None)

    out = tmp_path / "__test_output__"
    assert (out / "test_Q30.jpg").exists()
    assert "=== TEST: second.png ===" in window.log_view.toPlainText()
    assert window.test_button.isEnabled()


def test_main_window_no_media_warning(app, tmp_path, fake_boxes):
    ini = tmp_path / "d.ini"
    ini.write_bytes(b"[x]")
    window = MainWindow()
    window._on_files_dropped([ini])
    assert not window.compress_button.isEnabled()
    window._on_test()
    assert fake_boxes.last_instances[-1].title == "No media"


def test_main_window_ffmpeg_missing_blocks_compress(app, tmp_path,
                                                    fake_boxes, monkeypatch):
    monkeypatch.setattr(mw, "find_ffmpeg", lambda: None)
    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"v" * 64)
    window = MainWindow()
    window._on_files_dropped([mp4])
    window._on_compress()
    assert fake_boxes.last_instances[-1].title == "ffmpeg not found"
    assert window._running_items is None      # no worker started
    assert window.compress_button.isEnabled()


def test_main_window_cancel_sets_event(app):
    window = MainWindow()
    window._cancel_event = threading.Event()
    window.cancel_button.setEnabled(True)
    window._on_cancel()
    assert window._cancel_event.is_set()
    assert not window.cancel_button.isEnabled()
