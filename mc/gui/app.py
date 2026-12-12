"""Create and return a configured QApplication."""
from __future__ import annotations

from PySide6.QtWidgets import QApplication

_app_instance: QApplication | None = None


def create_app() -> QApplication:
    """Return the shared QApplication, creating it on first call.

    Reuses an existing QApplication (e.g. one created by a test) instead
    of constructing a second instance, which libshiboken forbids.
    """
    global _app_instance
    if _app_instance is None:
        _app_instance = QApplication.instance() or QApplication([])
        _app_instance.setApplicationName("Media Compressor")
    return _app_instance
