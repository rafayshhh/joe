"""Small list window showing file search results."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from joe.ui import theme

log = logging.getLogger(__name__)

PATH_ROLE = int(Qt.ItemDataRole.UserRole)


class FileResultsWindow(QWidget):
    """Double-click a result to open it, or reveal it in Explorer."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(theme.LIST_WINDOW_STYLE)
        self.resize(430, 380)

        root = QWidget(self)
        root.setObjectName("resultsRoot")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        self._title = QLabel("Results", root)
        self._title.setObjectName("resultsTitle")
        layout.addWidget(self._title)

        self._list = QListWidget(root)
        self._list.itemActivated.connect(self._open_item)
        layout.addWidget(self._list)

        hint = QLabel("Double-click to open", root)
        hint.setObjectName("resultsHint")
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        open_folder = QPushButton("Open folder", root)
        open_folder.clicked.connect(self._reveal_selected)
        close = QPushButton("Close", root)
        close.clicked.connect(self.hide)
        buttons.addWidget(open_folder)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def show_results(self, title: str, paths: list[Path], near: QRect) -> None:
        self._title.setText(title)
        self._list.clear()
        for path in paths:
            item = QListWidgetItem(f"{path.name}\n{path.parent}")
            item.setData(PATH_ROLE, str(path))
            item.setToolTip(str(path))
            self._list.addItem(item)
        if self._list.count():
            self._list.setCurrentRow(0)

        self._place_near(near)
        self.show()
        self.raise_()
        self.activateWindow()
        self._list.setFocus()

    def _place_near(self, near: QRect) -> None:
        x = near.left() - self.width() - 10
        y = near.center().y() - self.height() // 2
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if x < area.left():
                x = max(area.left(), min(near.right() + 10, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)

    def _selected_path(self) -> Path | None:
        item = self._list.currentItem()
        if item is None:
            return None
        return Path(item.data(PATH_ROLE))

    def _open_item(self, item: QListWidgetItem) -> None:
        path = Path(item.data(PATH_ROLE))
        if not path.exists():
            log.warning("Selected file no longer exists: %s", path)
            self._title.setText(f"File missing: {path.name}")
            return
        try:
            os.startfile(str(path))
            log.info("Opened %s", path)
        except OSError:
            log.exception("Could not open %s", path)
            self._title.setText(f"Could not open: {path.name}")

    def _reveal_selected(self) -> None:
        path = self._selected_path()
        if path is None:
            return
        if not path.exists():
            log.warning("Selected file no longer exists: %s", path)
            self._title.setText(f"File missing: {path.name}")
            return
        try:
            subprocess.Popen(["explorer.exe", f"/select,{path}"])
            log.info("Revealed %s in Explorer", path)
        except OSError:
            log.exception("Could not reveal %s", path)
            self._title.setText(f"Could not reveal: {path.name}")

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)
