"""Main application window for Media Compressor v2.

Layout contracts carried over from v1 (each one was a past bug fix):
- the action bar has a FIXED height and lives outside the splitters, so
  the tall settings form can never push the buttons off-screen;
- the settings form sits in a scroll area (small minimum height);
- status refreshes on a 10 s timer by polling item statuses (the worker
  thread never touches widgets);
- completion shows a summary dialog; a failed file verification offers
  OK (delete backups) / KEEP (keep them for restoring);
- a missing ffmpeg is reported before any work starts.

v2 changes: typed Settings/MediaItem/RunResult throughout; drops emit
raw paths and MainWindow does the scanning (so the recursive setting is
actually honoured — v1 hardcoded recursive=True on drop); Test levels
uses the SELECTED row (v1 always picked the first media item); image
output gains WEBP.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
)

from mc.gui.file_table import FileTable
from mc.gui.log_view import LogView
from mc.gui.settings_panel import SettingsPanel
from mc.models import (
    FINISHED_STATUSES,
    ItemStatus,
    MediaItem,
    MediaKind,
    RunResult,
)
from mc.pipeline import delete_backups, run_pipeline, verify_files
from mc.probe import find_ffmpeg
from mc.scanner import filter_items, scan
from mc.testlevels import run_levels
from mc.util import fmt_size

_STATUS_REFRESH_MS = 10_000


class DropArea(QFrame):
    """Dashed-border drop target for folders or files.

    v2 emits the raw dropped PATHS; MainWindow does the scanning and
    filtering (it owns the recursive setting — v1 hardcoded
    recursive=True here and the checkbox did nothing on drop).
    """

    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setFrameStyle(QFrame.StyledPanel)
        self.setObjectName("dropArea")
        self.setProperty("dragActive", False)
        layout = QVBoxLayout(self)
        label = QLabel("Drag folder or files here")
        label.setAlignment(Qt.AlignCenter)
        layout.addWidget(label)

    def _set_drag_active(self, active: bool) -> None:
        """Toggle the dragActive property; QSS repaints the border."""
        if self.property("dragActive") == active:
            return
        self.setProperty("dragActive", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_drag_active(True)

    def dragLeaveEvent(self, event) -> None:
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag_active(False)
        paths = [Path(QUrl.toLocalFile(url))
                 for url in event.mimeData().urls()]
        paths = [p for p in paths if p.exists()]
        if paths:
            self.files_dropped.emit(paths)
        event.acceptProposedAction()


class _WorkerThread(QThread):
    """Runs the compression pipeline off the GUI thread."""

    log_signal = Signal(str)
    result_signal = Signal(object)   # RunResult

    def __init__(self, items: list[MediaItem], settings,
                 cancel_event, parent=None):
        super().__init__(parent)
        self._items = items
        self._settings = settings
        self._cancel_event = cancel_event

    def run(self) -> None:
        result = run_pipeline(
            self._items,
            self._settings,
            log_cb=lambda msg: self.log_signal.emit(msg),
            cancel_event=self._cancel_event,
        )
        self.result_signal.emit(result)


class _TestThread(QThread):
    """Runs the multi-level test compression off the GUI thread."""

    log_signal = Signal(str)
    done_signal = Signal()

    def __init__(self, src: Path, kind: MediaKind, codec: str,
                 parent=None):
        super().__init__(parent)
        self._src = src
        self._kind = kind
        self._codec = codec

    def run(self) -> None:
        try:
            # output_dir=None -> __test_output__/ next to the source
            run_levels(self._src, self._kind, output_dir=None,
                       codec=self._codec,
                       log_cb=lambda msg: self.log_signal.emit(msg))
        except Exception as e:
            self.log_signal.emit(f"ERROR: {e}")
        finally:
            self.done_signal.emit()


class MainWindow(QMainWindow):
    """Top-level window: drop area, file table, settings, compress, log."""

    def __init__(self, root: Path | None = None):
        super().__init__()
        self.setWindowTitle("Media Compressor")
        self.resize(900, 640)
        self._root = root or Path.cwd()
        self._worker: _WorkerThread | None = None
        self._test_worker: _TestThread | None = None
        self._running_items: list[MediaItem] | None = None
        self._cancel_event: threading.Event | None = None
        self._compress_start = 0.0

        central = QFrame()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 1. Toolbar: fixed height, OUTSIDE every splitter — the action
        # buttons can never be pushed off-screen by tall content (the v1
        # contract, moved from the bottom row to the top).
        toolbar = QFrame()
        toolbar.setObjectName("toolbar")
        toolbar.setFixedHeight(52)
        tbar = QHBoxLayout(toolbar)
        tbar.setContentsMargins(12, 8, 12, 8)
        tbar.setSpacing(8)

        brand = QLabel("Media Compressor")
        brand.setObjectName("brandLabel")
        tbar.addWidget(brand)
        version = QLabel("v2")
        version.setObjectName("versionTag")
        tbar.addWidget(version)
        tbar.addSpacing(12)

        self.compress_button = QPushButton("Compress")
        self.compress_button.setProperty("role", "primary")
        self.compress_button.setEnabled(False)
        self.compress_button.setMinimumWidth(110)
        self.compress_button.clicked.connect(self._on_compress)
        tbar.addWidget(self.compress_button)

        self.test_button = QPushButton("Test levels")
        self.test_button.setProperty("role", "ghost")
        self.test_button.setEnabled(False)
        self.test_button.setMinimumWidth(100)
        self.test_button.setToolTip(
            "Compress selected file at multiple quality levels for comparison")
        self.test_button.clicked.connect(self._on_test)
        tbar.addWidget(self.test_button)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setProperty("role", "danger")
        self.cancel_button.setEnabled(False)
        self.cancel_button.setMinimumWidth(90)
        self.cancel_button.clicked.connect(self._on_cancel)
        tbar.addWidget(self.cancel_button)

        tbar.addStretch(1)

        self.log_toggle = QPushButton("Log")
        self.log_toggle.setProperty("role", "ghost")
        self.log_toggle.setCheckable(True)
        self.log_toggle.setChecked(True)
        self.log_toggle.setToolTip("Show / hide the log drawer")
        self.log_toggle.toggled.connect(self._on_toggle_log)
        tbar.addWidget(self.log_toggle)

        self.settings_toggle = QPushButton("Settings")
        self.settings_toggle.setProperty("role", "ghost")
        self.settings_toggle.setCheckable(True)
        self.settings_toggle.setChecked(True)
        self.settings_toggle.setToolTip(
            "Show / hide the settings inspector")
        self.settings_toggle.toggled.connect(self._on_toggle_settings)
        tbar.addWidget(self.settings_toggle)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedWidth(200)
        tbar.addWidget(self.progress_bar)

        layout.addWidget(toolbar)

        # 2. Body: left = file list, right = settings inspector,
        # bottom = log drawer.
        # The settings form is tall (20+ rows); keeping it in a scroll area
        # with a small minimum height means the toolbar can never be
        # pushed off-screen (the old fixed layout did exactly that).
        self.file_table = FileTable()
        self.file_table.files_dropped.connect(self._on_files_dropped)
        self.settings_panel = SettingsPanel()
        self.settings_scroll = QScrollArea()
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setWidget(self.settings_panel)
        self.settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.settings_scroll.setMinimumWidth(260)

        # The EMPTY state is the drop zone: a full-size dashed hero. After
        # the first load the table takes over and accepts drops itself,
        # so there is no wasted strip once files are on screen.
        self.drop_area = DropArea()
        self.drop_area.files_dropped.connect(self._on_files_dropped)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_area)
        self.stack.addWidget(self.file_table)
        self.stack.setCurrentIndex(0)

        mid_splitter = QSplitter(Qt.Horizontal)
        mid_splitter.addWidget(self.stack)
        mid_splitter.addWidget(self.settings_scroll)
        mid_splitter.setStretchFactor(0, 3)
        mid_splitter.setStretchFactor(1, 2)
        mid_splitter.setSizes([760, 320])

        self.log_view = LogView()
        self.log_view.setMinimumHeight(60)

        body_splitter = QSplitter(Qt.Vertical)
        body_splitter.addWidget(mid_splitter)
        body_splitter.addWidget(self.log_view)
        body_splitter.setStretchFactor(0, 1)
        body_splitter.setStretchFactor(1, 0)
        body_splitter.setSizes([560, 140])
        layout.addWidget(body_splitter, 1)

        # 3. Status label: status bar at the very bottom, always visible.
        self.status_label = QLabel("Ready")
        self.status_label.setObjectName("statusLabel")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                        QSizePolicy.Policy.Preferred)
        self.statusBar().addPermanentWidget(self.status_label, 1)

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(_STATUS_REFRESH_MS)
        self._status_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._status_timer.timeout.connect(self._refresh_status)

        self.setMinimumSize(760, 480)

    # -- slots ----------------------------------------------------------

    def _on_files_dropped(self, paths: list[Path]) -> None:
        """Scan dropped paths (folders recurse per settings), filter, load."""
        if self._running_items is not None:
            return
        settings = self.settings_panel.get_settings()
        items: list[MediaItem] = []
        for path in paths:
            items.extend(scan(path, recursive=settings.recursive))
        items = filter_items(items, settings)

        self.file_table.set_items(items)
        # empty state = hero drop zone; loaded = the table (which takes
        # drops itself from now on)
        self.stack.setCurrentIndex(1 if items else 0)
        has_files = any(item.kind in (MediaKind.VIDEO, MediaKind.IMAGE)
                        for item in items)
        self.compress_button.setEnabled(has_files)
        self.test_button.setEnabled(has_files)
        self.log_view.append_log(f"Loaded {len(items)} files")

    def _on_compress(self) -> None:
        settings = self.settings_panel.get_settings()
        items = self.file_table.get_items()
        jobs = [item for item in items
                if item.kind in (MediaKind.VIDEO, MediaKind.IMAGE)]
        if not jobs or self._running_items is not None:
            return
        if find_ffmpeg() is None:
            QMessageBox.critical(
                self,
                "ffmpeg not found",
                "Please install ffmpeg and add to PATH.",
            )
            return

        self._compress_start = time.monotonic()
        self._cancel_event = threading.Event()
        self._running_items = items
        for item in jobs:
            item.status = ItemStatus.PENDING
            item.out_path = None      # re-run cleanliness (v2 fields)
            item.error = ""
        self.compress_button.setEnabled(False)
        self.test_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress_bar.setRange(0, len(jobs))
        self._refresh_status()
        self._worker = _WorkerThread(jobs, settings, self._cancel_event, self)
        self._worker.log_signal.connect(self.log_view.append_log)
        self._worker.result_signal.connect(self._on_done)
        self._worker.finished.connect(self._worker.deleteLater)
        self._status_timer.start()
        self._worker.start()

    def _on_cancel(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
            self.cancel_button.setEnabled(False)
            self._refresh_status()

    def _on_toggle_log(self, checked: bool) -> None:
        """Collapse / expand the log drawer (splitter shrinks to the pane)."""
        self.log_view.setVisible(checked)

    def _on_toggle_settings(self, checked: bool) -> None:
        """Collapse / expand the settings inspector."""
        self.settings_scroll.setVisible(checked)

    def _refresh_status(self) -> None:
        if self._running_items is None:
            return

        active = []
        done = 0
        for row, item in enumerate(self._running_items):
            status = item.status
            cell = self.file_table.item(row, 3)
            if cell is not None and cell.text() != str(status):
                self.file_table.update_status(row, status)
            if status is ItemStatus.PROCESSING:
                active.append(item.path.name)
            elif status in FINISHED_STATUSES:
                done += 1

        total = self.progress_bar.maximum()
        self.progress_bar.setValue(done)
        elapsed = time.monotonic() - self._compress_start
        summary = (f"{done}/{total}  ({done * 100 // total}%)  "
                   f"已用 {int(elapsed)} 秒")
        cancelling = (self._cancel_event is not None
                      and self._cancel_event.is_set())
        if cancelling:
            current = "取消中…"
        else:
            current = "準備中…" if not done else "等待下一個檔案…"
            if done and elapsed > 0 and done < total:
                speed = done / elapsed
                summary += (f"  {speed:.2f} 檔/秒  "
                            f"剩餘約 {(total - done) / speed:.0f} 秒")
        if active:
            names = "、".join(active[:2])
            if len(active) > 2:
                names += f" 等 {len(active)} 個檔案"
            current = (f"{current}  {names}" if cancelling
                       else f"處理中：{names}")
        self.status_label.setToolTip("\n".join(active))
        self.status_label.setText(f"{summary}\n{current}")

    def _on_done(self, result: RunResult) -> None:
        self._status_timer.stop()
        self._refresh_status()
        self._running_items = None
        self._cancel_event = None
        self.compress_button.setEnabled(True)
        self.test_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        elapsed = result.elapsed

        # File verification: count at start vs. count at end. If files are
        # missing, list them and let the user decide about the backups:
        # OK = delete backups, KEEP = keep them (for restoring).
        items = [item for item in self.file_table.get_items()
                 if item.kind in (MediaKind.VIDEO, MediaKind.IMAGE)]
        v = verify_files(items)
        if v.missing:
            miss_lines = [
                f"檔案驗證失敗：開始 {v.start} 個檔案，結束 {v.end} 個檔案。",
                "缺少的檔案：",
            ]
            miss_lines.extend(f"  {p}" for p in v.missing)
            box = QMessageBox(self)
            box.setWindowTitle("檔案驗證")
            box.setText("\n".join(miss_lines))
            ok_btn = box.addButton(
                "OK (刪除備份)", QMessageBox.ButtonRole.AcceptRole)
            box.addButton(
                "KEEP (保留備份)", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == ok_btn:
                delete_backups(items)

        lines = [
            f"成功: {result.success}  "
            f"跳過: {result.skipped}  "
            f"取消: {result.cancelled}  "
            f"失敗: {result.failed}",
        ]
        if elapsed > 0:
            lines.append(f"耗時: {elapsed:.1f} 秒")
        # Saved space (total)
        if result.saved_bytes > 0:
            lines.append(f"節省空間: {fmt_size(result.saved_bytes)}")
        # Per-format savings (mp4 省多少 / png 省多少 …)
        if result.saved_by_ext:
            lines.append("")
            lines.append("各格式節省:")
            for s in result.saved_by_ext:
                lines.append(f"  {s['ext']:<6} {fmt_size(s['saved'])}")
        if v.missing:
            lines.append(f"檔案驗證: {v.end}/{v.start} 失敗 "
                         f"(缺 {len(v.missing)} 個)")
        else:
            lines.append(f"檔案驗證: {v.start}/{v.start} 通過")
        if result.stats:
            lines.append("")
            lines.append("─" * 30)
            for s in result.stats:
                lines.append(f"{s['count']:>5} {s['ext']}s  {s['action']}")
        if result.failed > 0:
            lines.append("")
            lines.append(f"失敗檔案 ({result.failed}):")
            lines.extend(f"  {p}" for p in result.failed_files[:20])
            if result.failed > 20:
                lines.append(f"  ... 及另外 {result.failed - 20} 個")
        self.status_label.setToolTip("")
        self.status_label.setText(lines[0] + f"  耗時 {elapsed:.1f} 秒")
        QMessageBox.information(self, "完成", "\n".join(lines))

    def _on_test(self) -> None:
        """Compress the SELECTED file at multiple quality levels.

        v2 improvement: uses the current table selection; v1 always
        picked the first media item and ignored the selection. Falls
        back to the first media item when nothing usable is selected.
        """
        items = self.file_table.get_items()
        if not items:
            return
        target = self.file_table.selected_item()
        if (target is None
                or target.kind not in (MediaKind.VIDEO, MediaKind.IMAGE)):
            target = next((i for i in items
                           if i.kind in (MediaKind.VIDEO, MediaKind.IMAGE)),
                          None)
        if target is None:
            QMessageBox.warning(self, "No media",
                                "No video or image file selected.")
            return

        if target.kind is MediaKind.VIDEO and find_ffmpeg() is None:
            QMessageBox.critical(self, "ffmpeg not found",
                                 "Please install ffmpeg and add to PATH.")
            return

        self.test_button.setEnabled(False)
        self.log_view.append_log(f"=== TEST: {target.path.name} ===")
        codec = str(self.settings_panel.get_settings().video_codec)
        self._test_worker = _TestThread(target.path, target.kind, codec, self)
        self._test_worker.log_signal.connect(self.log_view.append_log)
        self._test_worker.done_signal.connect(self._on_test_done)
        self._test_worker.finished.connect(self._test_worker.deleteLater)
        self._test_worker.start()

    def _on_test_done(self) -> None:
        self.test_button.setEnabled(True)
        self._test_worker = None
