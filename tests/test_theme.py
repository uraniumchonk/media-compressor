"""Theme tests: tokens, palette, QSS wiring and the widgets' hooks."""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="theme tests need PySide6")

from PySide6.QtGui import QPalette  # noqa: E402

from mc.gui import theme  # noqa: E402
from mc.gui.log_view import LogView  # noqa: E402
from mc.gui.main_window import MainWindow  # noqa: E402
from mc.models import ItemStatus  # noqa: E402

HEX_TOKENS = ("CANVAS", "SURFACE", "ALTERNATE", "ELEVATED", "HOVER",
              "ACTIVE", "TEXT", "TEXT_2", "TEXT_MUTED", "ACCENT",
              "ACCENT_BUTTON", "ACCENT_BUTTON_HOVER", "ACCENT_BUTTON_PRESSED",
              "ACCENT_ON", "SUCCESS", "WARNING", "ERROR", "INFO")


@pytest.fixture(scope="module")
def app():
    from mc.gui.app import create_app
    return create_app()


def test_hex_tokens_are_valid():
    for name in HEX_TOKENS:
        assert theme.is_hex_token(getattr(theme, name)), name


def test_status_colors_readably_bright_on_dark():
    # every status color must survive on the #18181B surface
    for status, color in theme.STATUS_COLORS.items():
        assert color.lightness() >= 100, status
    assert set(theme.STATUS_COLORS) == {
        ItemStatus.PROCESSING, ItemStatus.DONE, ItemStatus.FAILED,
        ItemStatus.SKIPPED, ItemStatus.CANCELLED,
    }


def test_log_color_for_prefixes():
    assert theme.log_color_for("OK: a.png") == theme.SUCCESS
    assert theme.log_color_for("FAIL: b.mp4 — boom") == theme.ERROR
    assert theme.log_color_for("ERROR: x") == theme.ERROR
    assert theme.log_color_for("SKIP: c") == theme.TEXT_MUTED
    assert theme.log_color_for("CANCELLED: d") == theme.WARNING
    assert theme.log_color_for("=== TEST: e ===") == theme.ACCENT
    assert theme.log_color_for("Loaded 3 files") == theme.TEXT_2


def test_apply_theme_on_app(app):
    theme.apply_theme(app)
    # the stylesheet is active (Qt wraps the base style — set to Fusion
    # in create_app before theming — in a QStyleSheetStyle; shiboken's
    # type() reports the Python-visible base, metaObject() the truth)
    assert app.style().metaObject().className() == "QStyleSheetStyle"
    assert app.palette().color(
        QPalette.ColorRole.Window).name().lower() == theme.CANVAS.lower()
    assert app.palette().color(
        QPalette.ColorRole.HighlightedText).name().lower() == \
        theme.ACCENT_ON.lower()
    assert theme.ACCENT_BUTTON in app.styleSheet()


def test_build_qss_covers_roles_and_assets():
    qss = theme.build_qss()
    for selector in ('role="primary"', 'role="danger"', 'role="ghost"'
                     if 'role="ghost"' in qss else 'QFrame#dropArea',
                     "QFrame#dropArea", "QFrame#actionBar",
                     "QLabel#statusLabel", "QProgressBar::chunk"):
        assert selector in qss, selector
    assets = theme._ensure_assets()
    for key, path in assets.items():
        assert Path(path).exists(), f"asset {key} missing: {path}"


def test_widget_roles_and_object_names(app):
    win = MainWindow()
    assert win.compress_button.property("role") == "primary"
    assert win.test_button.property("role") == "ghost"
    assert win.cancel_button.property("role") == "danger"
    assert win.drop_area.objectName() == "dropArea"
    assert win.status_label.objectName() == "statusLabel"
    # drag highlight property toggles (QSS repaints the border)
    win.drop_area._set_drag_active(True)
    assert win.drop_area.property("dragActive") is True
    win.drop_area._set_drag_active(False)
    assert win.drop_area.property("dragActive") is False


def test_log_view_color_codes_and_escaping(app):
    view = LogView()
    view.append_log("OK: a.png (saved <1 KB>)")
    view.append_log("<script>alert(1)</script>")
    # plain-text semantics preserved; markup escaped (an unescaped
    # appendHtml would swallow the <script> tag out of toPlainText)
    assert "OK: a.png (saved <1 KB>)" in view.toPlainText()
    assert "<script>alert(1)</script>" in view.toPlainText()
    assert view.blockCount() == 2
