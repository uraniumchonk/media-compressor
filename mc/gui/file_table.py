"""FileTable: a QTableWidget that displays and tracks MediaItems."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

from mc.models import ItemStatus, MediaItem
from mc.util import fmt_size


# Status -> foreground color mapping (v1 parity for processing/done/failed,
# plus colors for skipped/cancelled which v1 left uncolored).
_STATUS_COLORS = {
    ItemStatus.PROCESSING: QColor(Qt.GlobalColor.blue),
    ItemStatus.DONE: QColor(Qt.GlobalColor.green),
    ItemStatus.FAILED: QColor(Qt.GlobalColor.red),
    ItemStatus.SKIPPED: QColor(Qt.GlobalColor.darkGray),
    ItemStatus.CANCELLED: QColor(Qt.GlobalColor.darkYellow),
}


class FileTable(QTableWidget):
    """Table with columns Name | Type | Size | Status for MediaItems."""

    HEADERS = ["Name", "Type", "Size", "Status"]

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setColumnCount(len(self.HEADERS))
        self.setHorizontalHeaderLabels(self.HEADERS)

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
        """Apply the status foreground color to every cell in ``row``."""
        try:
            color = _STATUS_COLORS.get(ItemStatus(status))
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
