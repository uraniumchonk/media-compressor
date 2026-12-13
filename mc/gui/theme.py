"""Dark theme: design tokens, palette and QSS — single source of truth.

Design system (zinc dark, luminance stepping — hierarchy comes from
brightness steps, not shadows):

- canvas   #0E0E10  window background
- surface  #18181B  cards (file table, log)
- elevated #1F2024  inputs, buttons, table header
- hover    #2A2B30  hover states

Text is #F4F4F5 (never pure white on dark), secondary #A1A1AA,
muted #71717A. Borders are rgba(255,255,255,0.06-0.16).

The accent is violet (#7C3AED button / #A78BFA lines) — chosen to be
far from EVERY status hue (green/red/amber/blue/gray) so no two
semantic colors can be confused. Status colors use 400-level brights
for readability on dark (v1's darkGray/darkYellow were invisible).

Arrow/checkmark glyphs for QSS sub-controls are generated at runtime
(no binary assets in the repo); QSS ``url()`` points at them.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QPolygon,
)
from PySide6.QtWidgets import QApplication

from mc.models import ItemStatus

# -- tokens ----------------------------------------------------------------------

CANVAS = "#0E0E10"
SURFACE = "#18181B"
ALTERNATE = "#1B1B1F"
ELEVATED = "#1F2024"
HOVER = "#2A2B30"
ACTIVE = "#32333A"

TEXT = "#F4F4F5"
TEXT_2 = "#A1A1AA"
TEXT_MUTED = "#71717A"

BORDER = "rgba(255, 255, 255, 0.10)"
BORDER_STRONG = "rgba(255, 255, 255, 0.16)"
BORDER_SUBTLE = "rgba(255, 255, 255, 0.06)"

ACCENT = "#A78BFA"
ACCENT_BUTTON = "#7C3AED"
ACCENT_BUTTON_HOVER = "#8B5CF6"
ACCENT_BUTTON_PRESSED = "#6D28D9"
ACCENT_ON = "#FAFAFA"
SELECTION = "rgba(167, 139, 250, 0.18)"
SELECTION_STRONG = "rgba(167, 139, 250, 0.30)"

SUCCESS = "#4ADE80"
WARNING = "#FBBF24"
ERROR = "#F87171"
INFO = "#60A5FA"
DANGER_BORDER = "rgba(248, 113, 113, 0.45)"
DANGER_BG = "rgba(248, 113, 113, 0.12)"

# Status -> foreground color for the file table (dark-readable brights).
STATUS_COLORS = {
    ItemStatus.PROCESSING: QColor(INFO),
    ItemStatus.DONE: QColor(SUCCESS),
    ItemStatus.FAILED: QColor(ERROR),
    ItemStatus.SKIPPED: QColor(TEXT_MUTED),
    ItemStatus.CANCELLED: QColor(WARNING),
}

# Log line prefix -> color (longest prefixes first where they overlap).
LOG_COLORS = (
    ("CANCELLED:", WARNING),
    ("OK:", SUCCESS),
    ("FAIL:", ERROR),
    ("ERROR:", ERROR),
    ("SKIP:", TEXT_MUTED),
)


def log_color_for(msg: str) -> str:
    """The token color a log line should be drawn in."""
    if msg.startswith("==="):
        return ACCENT
    for prefix, color in LOG_COLORS:
        if msg.startswith(prefix):
            return color
    return TEXT_2


# -- runtime-generated QSS glyphs --------------------------------------------------

_ASSETS: dict[str, str] | None = None


def _asset_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "mc_theme_assets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _arrow(direction: str) -> Path:
    pm = QPixmap(10, 10)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(TEXT_2))
    if direction == "down":
        pts = [QPoint(2, 3), QPoint(8, 3), QPoint(5, 7)]
    else:
        pts = [QPoint(2, 7), QPoint(8, 7), QPoint(5, 3)]
    p.drawPolygon(QPolygon(pts))
    p.end()
    out = _asset_dir() / f"arrow_{direction}.png"
    pm.save(str(out))
    return out


def _check() -> Path:
    pm = QPixmap(16, 16)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(CANVAS))
    pen.setWidthF(2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    path = QPainterPath()
    path.moveTo(3.5, 8.5)
    path.lineTo(6.5, 11.5)
    path.lineTo(12.5, 4.5)
    p.drawPath(path)
    p.end()
    out = _asset_dir() / "check.png"
    pm.save(str(out))
    return out


def _ensure_assets() -> dict[str, str]:
    global _ASSETS
    if _ASSETS is None:
        _ASSETS = {
            "down": _arrow("down").as_posix(),
            "up": _arrow("up").as_posix(),
            "check": _check().as_posix(),
        }
    return _ASSETS


# -- palette -----------------------------------------------------------------------

def dark_palette() -> QPalette:
    """Dark QPalette so every NATIVE-drawn detail (arrows, caret, text)
    is dark-theme aware even where QSS does not reach."""
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(CANVAS))
    pal.setColor(QPalette.ColorRole.Base, QColor(SURFACE))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(ALTERNATE))
    pal.setColor(QPalette.ColorRole.Button, QColor(ELEVATED))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT_BUTTON))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(ACCENT_ON))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(ELEVATED))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(TEXT_MUTED))
    disabled = QPalette.ColorGroup.Disabled
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        pal.setColor(disabled, role, QColor(TEXT_MUTED))
    return pal


# -- stylesheet --------------------------------------------------------------------

def build_qss() -> str:
    """The full application stylesheet, built from the tokens above."""
    a = _ensure_assets()
    return f"""
/* -- base ---------------------------------------------------------------- */
QMainWindow, QDialog {{ background-color: {CANVAS}; }}
QWidget {{ color: {TEXT}; }}
QToolTip {{
    background-color: {ELEVATED}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 8px;
}}

/* -- surfaces (cards: table + log) ---------------------------------------- */
QTableWidget, QPlainTextEdit {{
    background-color: {SURFACE}; color: {TEXT};
    border: 1px solid {BORDER_SUBTLE}; border-radius: 8px;
    outline: none;
}}
QScrollArea {{ background-color: {CANVAS}; border: none; }}
QStatusBar {{ background-color: {CANVAS}; color: {TEXT_MUTED}; }}
QStatusBar::item {{ border: none; }}
QLabel#statusLabel {{ color: {TEXT_MUTED}; font-size: 11px; }}

/* -- file table ------------------------------------------------------------ */
QTableWidget {{
    gridline-color: {BORDER_SUBTLE};
    alternate-background-color: {ALTERNATE};
}}
QHeaderView::section {{
    background-color: {ELEVATED}; color: {TEXT_2};
    padding: 6px 10px; border: none;
    border-bottom: 1px solid {BORDER};
    font-weight: 600;
}}
QTableWidget::item {{ padding: 3px 6px; border: none; }}
QTableWidget::item:selected {{
    background-color: {SELECTION}; color: {TEXT};
}}
QPlainTextEdit {{ selection-background-color: {SELECTION_STRONG}; }}

/* -- inputs ------------------------------------------------------------------ */
QComboBox, QSpinBox, QLineEdit {{
    background-color: {ELEVATED}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 6px;
    padding: 4px 8px; selection-background-color: {SELECTION_STRONG};
}}
QComboBox:hover, QSpinBox:hover, QLineEdit:hover {{ border-color: {BORDER_STRONG}; }}
QComboBox:focus, QSpinBox:focus, QLineEdit:focus {{ border-color: {ACCENT}; }}
QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {{
    color: {TEXT_MUTED}; background-color: {SURFACE};
}}
QComboBox {{ padding-right: 24px; }}
QComboBox::drop-down {{
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 20px; border: none;
}}
QComboBox::down-arrow {{ image: url({a["down"]}); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{
    background-color: {ELEVATED}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 6px;
    selection-background-color: {SELECTION_STRONG};
    selection-color: {TEXT}; outline: none;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    background: transparent; border: none; width: 18px;
}}
QSpinBox::up-arrow {{
    image: url({a["up"]}); width: 10px; height: 10px;
    subcontrol-position: center; subcontrol-origin: padding;
}}
QSpinBox::down-arrow {{
    image: url({a["down"]}); width: 10px; height: 10px;
    subcontrol-position: center; subcontrol-origin: padding;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {HOVER}; border-radius: 4px; }}

/* -- checkboxes --------------------------------------------------------------- */
QCheckBox {{ spacing: 8px; color: {TEXT}; }}
QCheckBox::indicator {{
    width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid {BORDER}; background-color: {ELEVATED};
}}
QCheckBox::indicator:hover {{ border-color: {BORDER_STRONG}; }}
QCheckBox::indicator:checked {{
    background-color: {ACCENT_BUTTON_HOVER};
    border-color: {ACCENT_BUTTON_HOVER};
    image: url({a["check"]});
}}
QCheckBox::indicator:disabled {{ background-color: {SURFACE}; border-color: {BORDER_SUBTLE}; }}

/* -- buttons ------------------------------------------------------------------- */
QPushButton {{
    background-color: {ELEVATED}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 6px;
    padding: 6px 14px;
}}
QPushButton:hover {{ background-color: {HOVER}; border-color: {BORDER_STRONG}; }}
QPushButton:pressed {{ background-color: {ACTIVE}; }}
QPushButton:disabled {{
    background-color: {SURFACE}; color: {TEXT_MUTED};
    border-color: {BORDER_SUBTLE};
}}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton[role="primary"] {{
    background-color: {ACCENT_BUTTON}; color: {ACCENT_ON};
    border: 1px solid {ACCENT_BUTTON}; font-weight: 600;
}}
QPushButton[role="primary"]:hover {{ background-color: {ACCENT_BUTTON_HOVER}; border-color: {ACCENT_BUTTON_HOVER}; }}
QPushButton[role="primary"]:pressed {{ background-color: {ACCENT_BUTTON_PRESSED}; border-color: {ACCENT_BUTTON_PRESSED}; }}
QPushButton[role="primary"]:disabled {{
    background-color: {SURFACE}; color: {TEXT_MUTED};
    border-color: {BORDER_SUBTLE};
}}
QPushButton[role="danger"] {{
    background-color: transparent; color: {ERROR};
    border: 1px solid {DANGER_BORDER};
}}
QPushButton[role="danger"]:hover {{ background-color: {DANGER_BG}; }}
QPushButton[role="danger"]:disabled {{
    background-color: transparent; color: {TEXT_MUTED};
    border-color: {BORDER_SUBTLE};
}}

/* -- progress -------------------------------------------------------------------- */
QProgressBar {{
    background-color: {ELEVATED}; color: {TEXT};
    border: 1px solid {BORDER_SUBTLE}; border-radius: 7px;
    min-height: 14px; max-height: 14px;
    text-align: center; font-size: 9px;
}}
QProgressBar::chunk {{
    background-color: {ACCENT_BUTTON_HOVER}; border-radius: 6px;
}}

/* -- scrollbars ------------------------------------------------------------------- */
QScrollBar:vertical {{
    background: transparent; width: 10px; margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #3F3F46; border-radius: 5px; min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: #52525B; }}
QScrollBar:horizontal {{
    background: transparent; height: 10px; margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: #3F3F46; border-radius: 5px; min-width: 30px;
}}
QScrollBar::handle:horizontal:hover {{ background: #52525B; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* -- splitter ---------------------------------------------------------------------- */
QSplitter::handle {{ background-color: {CANVAS}; }}
QSplitter::handle:hover {{ background-color: {ACTIVE}; }}

/* -- drop area ---------------------------------------------------------------------- */
QFrame#dropArea {{
    background-color: {SURFACE}; color: {TEXT_2};
    border: 2px dashed #3F3F46; border-radius: 8px;
}}
QFrame#dropArea[dragActive="true"] {{
    border-color: {ACCENT}; background-color: rgba(167, 139, 250, 0.08);
    color: {ACCENT};
}}
QFrame#dropArea QLabel {{ font-size: 13px; }}

/* -- toolbar ---------------------------------------------------------------- */
QFrame#toolbar {{
    background-color: {SURFACE};
    border-bottom: 1px solid {BORDER_SUBTLE};
}}
QLabel#brandLabel {{ font-weight: 700; font-size: 13px; }}
QLabel#versionTag {{ color: {ACCENT}; font-size: 10px; font-weight: 600; }}
QPushButton[role="ghost"]:checked {{
    background-color: {SELECTION}; border-color: {ACCENT}; color: {TEXT};
}}
"""


# -- application wiring ----------------------------------------------------------------

def apply_theme(app: QApplication) -> None:
    """Dark palette + stylesheet on the shared application."""
    app.setPalette(dark_palette())
    app.setStyleSheet(build_qss())


def is_hex_token(value: str) -> bool:
    """True for the flat #RRGGBB tokens (rgba() values are not hex)."""
    return bool(re.fullmatch(r"#[0-9A-Fa-f]{6}", value))


__all__ = [
    "CANVAS", "SURFACE", "ALTERNATE", "ELEVATED", "HOVER", "ACTIVE",
    "TEXT", "TEXT_2", "TEXT_MUTED",
    "BORDER", "BORDER_STRONG", "BORDER_SUBTLE",
    "ACCENT", "ACCENT_BUTTON", "ACCENT_BUTTON_HOVER",
    "ACCENT_BUTTON_PRESSED", "ACCENT_ON", "SELECTION", "SELECTION_STRONG",
    "SUCCESS", "WARNING", "ERROR", "INFO", "DANGER_BORDER", "DANGER_BG",
    "STATUS_COLORS", "LOG_COLORS", "log_color_for",
    "dark_palette", "build_qss", "apply_theme", "is_hex_token",
]
