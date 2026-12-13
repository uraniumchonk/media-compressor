"""Create and return a configured QApplication."""
from __future__ import annotations

from PySide6.QtWidgets import QApplication

from mc.gui.theme import apply_theme

_app_instance: QApplication | None = None


def create_app() -> QApplication:
    """Return the shared QApplication, creating it on first call.

    Reuses an existing QApplication (e.g. one created by a test) instead
    of constructing a second instance, which libshiboken forbids. The
    dark theme (palette + QSS) is applied once, on first creation —
    Fusion is the base style so QSS sub-control rendering is consistent
    across platforms.
    """
    global _app_instance
    if _app_instance is None:
        _app_instance = QApplication.instance() or QApplication([])
        _app_instance.setStyle("Fusion")
        _app_instance.setApplicationName("Media Compressor")
        apply_theme(_app_instance)
    return _app_instance
