"""LogView: a read-only QPlainTextEdit that appends timestamped log lines."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QPlainTextEdit


class LogView(QPlainTextEdit):
    """Read-only, monospace log display that auto-trims old lines."""

    MAX_BLOCKS = 1000

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(self.MAX_BLOCKS)
        font = QFont()
        font.setFamily("monospace")
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(font)

    def append_log(self, msg: str) -> None:
        """Append a timestamped log line and scroll to the bottom."""
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.appendPlainText(f"[{timestamp}] {msg}")
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
