"""Borderless text box that appears beside Joe while he is listening."""

from __future__ import annotations

from PyQt6.QtCore import QRect, Qt, pyqtSignal
from PyQt6.QtWidgets import QLineEdit, QWidget

from joe.ui import theme


class CommandInput(QWidget):
    """Single-line command entry. Enter submits, Escape dismisses."""

    submitted = pyqtSignal(str)
    dismissed = pyqtSignal()
    typing = pyqtSignal()

    GAP = 10

    def __init__(self, width: int, placeholder: str = "type a command…") -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._edit = QLineEdit(self)
        self._edit.setPlaceholderText(placeholder)
        self._edit.setStyleSheet(theme.INPUT_STYLE)
        self._edit.setClearButtonEnabled(False)
        self._edit.returnPressed.connect(self._submit)
        self._edit.textEdited.connect(lambda _: self.typing.emit())

        height = self._edit.sizeHint().height() + 2
        self.resize(width, height)
        self._edit.setGeometry(0, 0, width, height)

        self._anchor = QRect()

    def set_anchor(self, rect: QRect) -> None:
        """Rect is Joe's window geometry; the box sits beside him."""
        self._anchor = rect
        self._reposition()

    def _reposition(self) -> None:
        if self._anchor.isNull():
            return
        x = self._anchor.right() + self.GAP
        y = self._anchor.center().y() - self.height() // 2

        screen = self.screen()
        if screen is not None:
            area = screen.availableGeometry()
            if x + self.width() > area.right():
                x = self._anchor.left() - self.width() - self.GAP
            y = min(max(y, area.top()), area.bottom() - self.height())
        self.move(x, y)

    def open(self) -> None:
        self._edit.clear()
        self._reposition()
        self.show()
        self.raise_()
        self.activateWindow()
        self._edit.setFocus()

    def close_input(self) -> None:
        self._edit.clear()
        self.hide()

    def _submit(self) -> None:
        text = self._edit.text().strip()
        if not text:
            return
        self._edit.clear()
        self.submitted.emit(text)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismissed.emit()
            event.accept()
            return
        super().keyPressEvent(event)
