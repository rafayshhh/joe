"""Preview and confirmation popup for Joe's file organization plans."""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import QRect, Qt, pyqtSignal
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

from joe.actions.organize_files import MovePlan, apply_plan, undo_last
from joe.ui import theme

log = logging.getLogger(__name__)


class OrganizePreviewWindow(QWidget):
    """Shows proposed file moves so the user can Apply, Undo Last, or Cancel."""

    action_completed = pyqtSignal(str)

    def __init__(self, history_path: Path) -> None:
        super().__init__()
        self._history_path = history_path
        self._plan: MovePlan | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(theme.LIST_WINDOW_STYLE)
        self.resize(460, 410)

        root = QWidget(self)
        root.setObjectName("resultsRoot")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self._title = QLabel("Organize Preview", root)
        self._title.setObjectName("resultsTitle")
        layout.addWidget(self._title)

        self._summary = QLabel("", root)
        self._summary.setObjectName("resultsHint")
        self._summary.setWordWrap(True)
        layout.addWidget(self._summary)

        self._list = QListWidget(root)
        layout.addWidget(self._list)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._apply_btn = QPushButton("Apply", root)
        self._apply_btn.clicked.connect(self._on_apply)
        self._undo_btn = QPushButton("Undo Last", root)
        self._undo_btn.clicked.connect(self._on_undo)
        close_btn = QPushButton("Cancel", root)
        close_btn.clicked.connect(self.hide)
        buttons.addWidget(self._apply_btn)
        buttons.addWidget(self._undo_btn)
        buttons.addStretch(1)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

    def show_plan(self, plan: MovePlan, near: QRect) -> None:
        self._plan = plan
        self._title.setText(f"Organize {plan.root.name} ({len(plan.moves)} files)")
        summary_parts = [f"{cat}: {count}" for cat, count in sorted(plan.summary.items())]
        self._summary.setText(" • ".join(summary_parts))

        self._list.clear()
        for move in plan.moves:
            self._list.addItem(
                QListWidgetItem(f"{move.source.name}  ->  {move.category}/{move.destination.name}")
            )

        self._apply_btn.setEnabled(bool(plan.moves))
        self._place_near(near)
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_apply(self) -> None:
        if self._plan is None:
            return
        plan = self._plan
        self._plan = None          # null out immediately to block double-apply
        self._apply_btn.setEnabled(False)
        result = apply_plan(plan, self._history_path)
        self.hide()
        self.action_completed.emit(result.message)

    def _on_undo(self) -> None:
        result = undo_last(self._history_path)
        self.hide()
        self.action_completed.emit(result.message)

    def _place_near(self, near: QRect) -> None:
        x = near.left() - self.width() - 12
        y = near.center().y() - self.height() // 2
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if x < area.left():
                x = max(area.left(), min(near.right() + 12, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)
