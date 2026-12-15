"""Speech bubble for short status messages above Joe."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, Qt, QTimer
from PyQt6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen, QPolygon
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from joe.ui import theme


class SpeechBubble(QWidget):
    """A frameless rounded bubble with a tail, auto-hiding after a delay."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._label = QLabel(self)
        self._label.setWordWrap(True)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = self._label.font()
        font.setPixelSize(12)
        self._label.setFont(font)
        self._label.setStyleSheet(f"color: {theme.TEXT};")

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

        self._anchor = QPoint(0, 0)

    def say(self, text: str, duration_ms: int) -> None:
        self._label.setText(text)
        self._resize_to_text(text)
        self._reposition()
        self.show()
        self.raise_()
        self._hide_timer.start(max(500, duration_ms))

    def set_anchor(self, point: QPoint) -> None:
        """Point is the top-centre of Joe; the bubble sits just above it."""
        self._anchor = point
        if self.isVisible():
            self._reposition()

    def _resize_to_text(self, text: str) -> None:
        metrics = QFontMetrics(self._label.font())
        available = theme.MAX_BUBBLE_WIDTH - 2 * theme.PADDING
        rect = metrics.boundingRect(
            QRect(0, 0, available, 1000),
            int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignCenter),
            text,
        )
        width = max(90, rect.width() + 2 * theme.PADDING)
        height = rect.height() + 2 * theme.PADDING + theme.TAIL_HEIGHT
        self.resize(width, height)
        self._label.setGeometry(
            theme.PADDING,
            theme.PADDING,
            width - 2 * theme.PADDING,
            height - 2 * theme.PADDING - theme.TAIL_HEIGHT,
        )

    def _reposition(self) -> None:
        x = self._anchor.x() - self.width() // 2
        y = self._anchor.y() - self.height() - 4
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = min(max(x, area.left()), max(area.left(), area.right() - self.width() + 1))
            y = min(max(y, area.top()), max(area.top(), area.bottom() - self.height() + 1))
        self.move(x, y)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        body = QRect(1, 1, self.width() - 2, self.height() - theme.TAIL_HEIGHT - 2)
        path = QPainterPath()
        path.addRoundedRect(float(body.x()), float(body.y()), float(body.width()),
                            float(body.height()), theme.RADIUS, theme.RADIUS)

        painter.setPen(QPen(QColor(theme.BORDER), 2))
        painter.setBrush(QColor(theme.BACKGROUND))
        painter.drawPath(path)

        # Tail, drawn so its top edge overlaps the body outline.
        centre = self.width() // 2
        tail = QPolygon([
            QPoint(centre - 7, body.bottom() - 1),
            QPoint(centre + 7, body.bottom() - 1),
            QPoint(centre, self.height() - 1),
        ])
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawPolygon(tail)
        inner = QPolygon([
            QPoint(centre - 4, body.bottom() - 2),
            QPoint(centre + 4, body.bottom() - 2),
            QPoint(centre, self.height() - 5),
        ])
        painter.setBrush(QColor(theme.BACKGROUND))
        painter.drawPolygon(inner)
