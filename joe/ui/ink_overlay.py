"""Transparent click-through fullscreen holographic ink overlay for Joe."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QWidget

from joe.ui import theme


class InkOverlay(QWidget):
    """Draws neon cyan/magenta annotations over the desktop without stealing focus."""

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
        self._shapes: list[dict] = []
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.clear)

    def show_shapes(self, shapes: list[dict], duration_ms: int = 8000) -> None:
        self._shapes = list(shapes or [])
        if not self._shapes:
            self.clear()
            return
        screen = QApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
        self.show()
        self.raise_()
        self.update()
        if duration_ms > 0:
            self._hide_timer.start(duration_ms)

    def clear(self) -> None:
        self._hide_timer.stop()
        self._shapes = []
        self.hide()

    def paintEvent(self, _event) -> None:
        if not self._shapes:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))

        for shape in self._shapes:
            kind = str(shape.get("type", "circle")).lower()
            color_name = str(shape.get("color", "magenta")).lower()
            color = QColor(theme.ACCENT if color_name == "cyan" else theme.BORDER)
            try:
                pen_w = float(shape.get("width", 3.0))
            except (TypeError, ValueError):
                pen_w = 3.0
            pen = QPen(color, max(0.5, pen_w))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)

            if kind in {"line", "arrow"}:
                x1, y1 = _coord(shape.get("x1", 0.4), w), _coord(shape.get("y1", 0.5), h)
                x2, y2 = _coord(shape.get("x2", 0.6), w), _coord(shape.get("y2", 0.5), h)
                painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
                if kind == "arrow":
                    angle = math.atan2(y2 - y1, x2 - x1)
                    head = 14.0
                    for delta in (2.6, -2.6):
                        hx = x2 + head * math.cos(angle + delta)
                        hy = y2 + head * math.sin(angle + delta)
                        painter.drawLine(QPointF(x2, y2), QPointF(hx, hy))
            elif kind == "circle":
                cx, cy = _coord(shape.get("x", 0.5), w), _coord(shape.get("y", 0.5), h)
                try:
                    r = float(shape.get("r", 60.0))
                except (TypeError, ValueError):
                    r = 60.0
                if 0 < r <= 1.0:
                    r *= min(w, h)
                painter.drawEllipse(QPointF(cx, cy), r, r)
            elif kind == "box":
                x = _coord(shape.get("x", 0.4), w)
                y = _coord(shape.get("y", 0.4), h)
                bw = _coord(shape.get("w", 0.2), w)
                bh = _coord(shape.get("h", 0.15), h)
                painter.drawRoundedRect(QRectF(x, y, bw, bh), 8.0, 8.0)
            elif kind == "text":
                tx = _coord(shape.get("x", 0.5), w)
                ty = _coord(shape.get("y", 0.5), h)
                label = str(shape.get("text", ""))
                if label:
                    painter.setFont(QFont("Consolas", 14, QFont.Weight.Bold))
                    painter.drawText(QPointF(tx, ty), label)


def _coord(val: object, span: float) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return span * 0.5
    if 0.0 <= num <= 1.0:
        return num * span
    return num
