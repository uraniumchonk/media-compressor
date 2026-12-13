"""FileTable: a QTableWidget that displays and tracks MediaItems."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
)

from mc.gui.theme import STATUS_COLORS
from mc.models import ItemStatus, MediaItem
from mc.util import fmt_size


class FileTable(QTableWidget):
    """Table with columns Name | Type | Size | Status for MediaItems.

    Once files are on screen the TABLE itself is a drop target (the
    empty-state hero drop zone gives way to it), so adding more files
    never needs a dedicated strip.
    """

    HEADERS = ["Name", "Type", "Size", "Status"]

    files_dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setColumnCount(len(self.HEADERS))
        self.setHorizontalHeaderLabels(self.HEADERS)
        header = self.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

    # -- drop target ------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(QUrl.toLocalFile(url))
                 for url in event.mimeData().urls()]
        paths = [p for p in paths if p.exists()]
        if paths:
            self.files_dropped.emit(paths)
        event.acceptProposedAction()

    def set_items(self, items: list[MediaItem]) -> None:
        """Clear the table and populate rows from ``items``."""
        self.setRowCount(len(items))
        for row, item in enumerate(items):
            name_item = QTableWidgetItem(item.path.name)
            name_item.setData(Qt.ItemDataRole.UserRole, item)
            self.setItem(row, 0, name_item)
            self.setItem(row, 1, QTableWidgetItem(str(item.kind)))
            self.setItem(row, 2, QTableWidgetItem(fmt_size(item.size)))
            self.setItem(row, 3, QTableWidgetItem(str(item.status)))
            self._apply_status_color(row, item.status)

    def update_status(self, row: int, status: ItemStatus | str) -> None:
        """Update the status cell text and foreground color for ``row``."""
        cell = self.item(row, 3)
        if cell is not None:
            cell.setText(str(status))
        self._apply_status_color(row, status)

    def get_items(self) -> list[MediaItem]:
        """Return the MediaItems stored in the first cell of each row."""
        items: list[MediaItem] = []
        for row in range(self.rowCount()):
            cell = self.item(row, 0)
            if cell is None:
                continue
            item = cell.data(Qt.ItemDataRole.UserRole)
            if isinstance(item, MediaItem):
                items.append(item)
        return items

    def selected_item(self) -> MediaItem | None:
        """The MediaItem of the first selected row, if any."""
        rows = self.selectionModel().selectedRows()
        if not rows:
            return None
        cell = self.item(rows[0].row(), 0)
        if cell is None:
            return None
        item = cell.data(Qt.ItemDataRole.UserRole)
        return item if isinstance(item, MediaItem) else None

    def _apply_status_color(self, row: int, status: ItemStatus | str) -> None:
        """Apply the status foreground color to every cell in ``row``.

        Colors live in ``mc.gui.theme.STATUS_COLORS`` (dark-readable
        brights; v1's darkGray/darkYellow were invisible on dark).
        """
        try:
            color = STATUS_COLORS.get(ItemStatus(status))
        except ValueError:
            color = None
        for col in range(self.columnCount()):
            cell = self.item(row, col)
            if cell is None:
                continue
            if color is None:
                cell.setForeground(QBrush())  # reset to default
            else:
                cell.setForeground(QBrush(color))
