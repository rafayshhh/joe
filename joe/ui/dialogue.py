"""Glassmorphic cyberpunk dialogue panel for Joe's emotional conversations."""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from joe.ui import theme


class DialoguePanel(QWidget):
    """Sci-fi holographic card showing Joe's spoken/typed emotional replies."""

    sleep_clicked = pyqtSignal()

    GAP = 12

    def __init__(self, width: int = 340, max_height: int = 260, *, reduced_motion: bool = False) -> None:
        super().__init__()
        self._panel_width = width
        self._max_height = max_height
        self._reduced_motion = reduced_motion
        self._anchor = QRect()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(theme.DIALOGUE_STYLE)

        root = QWidget(self)
        root.setObjectName("dialogueRoot")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(6)

        header_row = QHBoxLayout()
        header_row.setSpacing(6)
        self._header = QLabel("JOE • ONLINE", root)
        self._header.setObjectName("dialogueHeader")
        self._close_btn = QPushButton("×", root)
        self._close_btn.setObjectName("dialogueClose")
        self._close_btn.setFixedSize(20, 20)
        self._close_btn.clicked.connect(self._on_close)
        header_row.addWidget(self._header)
        header_row.addStretch(1)
        header_row.addWidget(self._close_btn)
        layout.addLayout(header_row)

        self._scroll = QScrollArea(root)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.viewport().setStyleSheet("background: transparent;")

        self._text = QLabel("", self._scroll)
        self._text.setObjectName("dialogueText")
        self._text.setWordWrap(True)
        self._text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._text)
        layout.addWidget(self._scroll)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

        self._type_timer = QTimer(self)
        self._type_timer.setInterval(55)
        self._type_timer.timeout.connect(self._type_tick)
        self._full_text = ""
        self._words: list[str] = []
        self._word_idx = 0
        self._audio_synced = False
        self._opacity_effect = QGraphicsOpacityEffect(root)
        root.setGraphicsEffect(self._opacity_effect)
        self._fade_in = QPropertyAnimation(self._opacity_effect, b"opacity", self)
        self._fade_in.setDuration(190)
        self._fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.resize(self._panel_width, 110)

    def set_anchor(self, rect: QRect) -> None:
        self._anchor = rect
        if self.isVisible():
            self._reposition()

    def show_message(
        self,
        text: str,
        *,
        status: str = "PRESENT",
        duration_ms: int | None = None,
        audio_synced: bool = False,
    ) -> None:
        self._hide_timer.stop()
        self._type_timer.stop()
        self._header.setText(f"JOE • {status}")
        self._full_text = text or ""
        self._words = self._full_text.split(" ") if self._full_text else []
        self._audio_synced = bool(audio_synced and len(self._words) > 1 and not self._reduced_motion)
        if len(self._words) > 2 and not self._reduced_motion:
            self._word_idx = 1
            self._text.setText(self._words[0])
            self._resize_to_content(self._full_text)
            if not self._audio_synced:
                self._type_timer.start()
        else:
            self._word_idx = len(self._words)
            self._text.setText(self._full_text)
            self._resize_to_content(self._full_text)
        self._reposition()
        if not self.isVisible() and not self._reduced_motion:
            self._fade_in.stop()
            self._opacity_effect.setOpacity(0.0)
            self._fade_in.setStartValue(0.0)
            self._fade_in.setEndValue(1.0)
        self.show()
        self.raise_()
        if self._reduced_motion:
            self._opacity_effect.setOpacity(1.0)
        elif self._opacity_effect.opacity() < 1.0:
            self._fade_in.start()
        if duration_ms is not None and duration_ms > 0:
            self._hide_timer.start(duration_ms)

    def sync_audio_progress(self, position_ms: int, duration_ms: int) -> None:
        """Reveal words in sync with audio playback position."""
        if not self._words or not self._audio_synced:
            return
        if duration_ms <= 0:
            return
        frac = max(0.0, min(1.0, float(position_ms) / float(duration_ms)))
        target = max(1, min(len(self._words), round(frac * len(self._words))))
        if target > self._word_idx:
            self._word_idx = target
            self._text.setText(" ".join(self._words[: self._word_idx]))
            sb = self._scroll.verticalScrollBar()
            if sb is not None:
                QTimer.singleShot(0, lambda s=sb: s.setValue(s.maximum()))

    def finish_audio_sync(self) -> None:
        """Ensure full text is visible when audio finishes or is interrupted."""
        self._audio_synced = False
        self._type_timer.stop()
        if self._full_text and self._word_idx < len(self._words):
            self._word_idx = len(self._words)
            self._text.setText(self._full_text)

    def _type_tick(self) -> None:
        if self._word_idx >= len(self._words):
            self._type_timer.stop()
            return
        self._word_idx = min(len(self._words), self._word_idx + 1)
        self._text.setText(" ".join(self._words[: self._word_idx]))
        sb = self._scroll.verticalScrollBar()
        if sb is not None:
            QTimer.singleShot(0, lambda s=sb: s.setValue(s.maximum()))

    def set_status(self, status: str) -> None:
        self._header.setText(f"JOE • {status}")

    def _on_close(self) -> None:
        self.hide()
        self.sleep_clicked.emit()

    def _resize_to_content(self, measure_text: str | None = None) -> None:
        current = self._text.text()
        if measure_text is not None:
            self._text.setText(measure_text)
        self._text.setFixedWidth(self._panel_width - 46)
        self._text.adjustSize()
        self._text.updateGeometry()
        content_h = self._text.sizeHint().height() + 52
        if measure_text is not None:
            self._text.setText(current)
        height = max(84, min(self._max_height, content_h))
        self.resize(self._panel_width, height)

    def _reposition(self) -> None:
        if self._anchor.isNull():
            return
        x = self._anchor.left() - self.width() - self.GAP
        y = self._anchor.top() + (self._anchor.height() - self.height()) // 2
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if x < area.left():
                x = min(self._anchor.right() + self.GAP, area.right() - self.width() + 1)
            x = min(max(x, area.left()), max(area.left(), area.right() - self.width() + 1))
            y = min(max(y, area.top()), max(area.top(), area.bottom() - self.height() + 1))
        self.move(x, y)
