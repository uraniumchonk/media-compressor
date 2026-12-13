"""LogView: a read-only QPlainTextEdit that appends timestamped log lines.

Lines are color-coded by severity (theme tokens): OK green, FAIL/ERROR
red, SKIP muted, CANCELLED amber, TEST headers accent, everything else
secondary. Markup is escaped, so plain-text semantics (toPlainText,
trimming) are unchanged.
"""
from __future__ import annotations

from datetime import datetime
from html import escape

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QPlainTextEdit

from mc.gui.theme import TEXT_MUTED, log_color_for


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
        """Append a timestamped, severity-colored log line; scroll to end."""
        timestamp = datetime.now().strftime("%H:%M:%S")
        color = log_color_for(msg)
        html = (
            f'<span style="color:{TEXT_MUTED};">[{timestamp}]</span> '
            f'<span style="color:{color};">{escape(msg)}</span>'
        )
        self.appendHtml(html)
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
