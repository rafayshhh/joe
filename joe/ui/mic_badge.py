"""Small mic-off badge drawn over Joe while the microphone is muted."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from joe.ui import theme

SIZE = 34


class MicOffBadge(QWidget):
    """A dark circle with a microphone and a slash through it.

    Drawn rather than loaded so it scales with the window and needs no asset.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(SIZE, SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setToolTip("Microphone muted")
        self.hide()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        circle = QRectF(1, 1, SIZE - 2, SIZE - 2)
        painter.setPen(QPen(QColor(theme.BORDER), 2))
        painter.setBrush(QColor(theme.BACKGROUND))
        painter.drawEllipse(circle)

        # Microphone: a rounded capsule on a short stand.
        body = QRectF(SIZE / 2 - 3.5, SIZE * 0.26, 7, 11)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.TEXT))
        painter.drawRoundedRect(body, 3.5, 3.5)

        painter.setPen(QPen(QColor(theme.TEXT), 2))
        painter.drawArc(QRectF(SIZE / 2 - 6, SIZE * 0.42, 12, 10), 180 * 16, 180 * 16)
        painter.drawLine(QPointF(SIZE / 2, SIZE * 0.66), QPointF(SIZE / 2, SIZE * 0.76))

        painter.setPen(QPen(QColor(theme.BORDER), 3))
        painter.drawLine(
            QPointF(SIZE * 0.24, SIZE * 0.76),
            QPointF(SIZE * 0.76, SIZE * 0.24),
        )
