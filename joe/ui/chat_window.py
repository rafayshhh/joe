"""Persistent chat window for Joe – text + voice input, scrollable history.

Provides a cyberpunk-themed chat panel where the user can:
  - Type messages and press Enter (or the ➤ send button) to talk to Joe.
  - Click the 🎤 mic button to trigger the existing voice-capture pipeline.
  - See the full conversation history as styled message bubbles.
  - Toggle TTS output with the speaker button.

Signals emitted to the outside world:
  command_entered  – user submitted a message (typed or spoken)
  wake_requested   – mic button clicked; caller should trigger machine.wake()
  close_requested  – user closed the panel
"""

from __future__ import annotations

import logging
from datetime import datetime

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from joe.ui import theme

log = logging.getLogger(__name__)

# ─── Sizing constants ───────────────────────────────────────────────────────
WINDOW_WIDTH = 380
WINDOW_MIN_HEIGHT = 420
WINDOW_MAX_HEIGHT = 680
BUBBLE_MAX_WIDTH = 280
INPUT_HEIGHT = 42
HEADER_HEIGHT = 36


# ─── Emotion accent colours ─────────────────────────────────────────────────
_EMOTION_ACCENT: dict[str, str] = {
    "lonely_fix": "#fb7185",
    "empathetic": "#e11d48",
    "quiet_comfort": "#fda4af",
    "guarded_deflection": "#ffb86c",
    "playful_tease": "#ff3b4e",
    "proud_warmth": "#fb923c",
    "warm": theme.BORDER,
    "attentive": theme.ACCENT,
    "playful": "#ff3b4e",
    "reflective": "#f43f5e",
}


def _emotion_color(emotion: str) -> str:
    return _EMOTION_ACCENT.get(emotion, theme.BORDER)


# ─── Individual message bubble ──────────────────────────────────────────────

class MessageBubble(QWidget):
    """A single chat message rendered as a rounded bubble."""

    def __init__(
        self,
        text: str,
        is_user: bool,
        emotion: str = "warm",
        timestamp: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._is_user = is_user

        outer = QHBoxLayout(self)
        outer.setContentsMargins(6, 2, 6, 2)
        outer.setSpacing(0)

        bubble = QWidget(self)
        bubble.setObjectName("userBubble" if is_user else "anaBubble")
        bubble.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        bubble.setMaximumWidth(BUBBLE_MAX_WIDTH)

        inner = QVBoxLayout(bubble)
        inner.setContentsMargins(10, 7, 10, 7)
        inner.setSpacing(2)

        self._label = QLabel(text, bubble)
        label = self._label
        label.setWordWrap(True)
        label.setMaximumWidth(BUBBLE_MAX_WIDTH - 24)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

        speaker = QLabel("YOU" if is_user else "JOE", bubble)
        speaker.setStyleSheet(
            f"color: {theme.ACCENT if is_user else theme.BORDER}; "
            f"font-size: 9px; font-weight: bold; letter-spacing: 1px;"
        )
        inner.addWidget(speaker)

        if is_user:
            bg = theme.OBSIDIAN_USER
            border_css = f"border: 1px solid {theme.ACCENT}; border-radius: 12px;"
        else:
            accent = _emotion_color(emotion)
            bg = theme.OBSIDIAN_CARD
            border_css = (
                f"border: 1px solid {theme.BORDER_SUBTLE}; "
                f"border-left: 3px solid {accent}; "
                f"border-radius: 12px;"
            )

        label.setStyleSheet(f"color: {theme.TEXT}; font-size: 13px;")
        bubble.setStyleSheet(
            f"QWidget#{bubble.objectName()} {{ background: {bg}; {border_css} }}"
        )

        inner.addWidget(label)

        if timestamp:
            ts_label = QLabel(timestamp, bubble)
            ts_label.setStyleSheet(
                f"color: {theme.TEXT_DIM}; font-size: 9px; padding: 0;"
            )
            ts_label.setAlignment(
                Qt.AlignmentFlag.AlignRight if is_user else Qt.AlignmentFlag.AlignLeft
            )
            inner.addWidget(ts_label)

        if is_user:
            outer.addStretch(1)
            outer.addWidget(bubble)
        else:
            outer.addWidget(bubble)
            outer.addStretch(1)

    def set_text(self, text: str) -> None:
        self._label.setText(text)


# ─── Auto-scrolling chat area ────────────────────────────────────────────────

class ChatScrollArea(QScrollArea):
    """Hosts the message bubbles and auto-scrolls to the latest one."""

    def __init__(self, parent: QWidget | None = None, *, reduced_motion: bool = False) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:vertical { width: 5px; background: transparent; }"
            f"QScrollBar::handle:vertical {{ background: {theme.BORDER_SUBTLE}; border-radius: 2px; min-height: 20px; }}"
        )

        self._content = QWidget(self)
        self._content.setStyleSheet("background: transparent;")
        self._layout = QVBoxLayout(self._content)
        self._layout.setContentsMargins(0, 6, 0, 6)
        self._layout.setSpacing(4)
        self._layout.addStretch(1)
        self.setWidget(self._content)
        self._reduced_motion = reduced_motion

    def add_bubble(self, bubble: MessageBubble, *, animate: bool = True) -> None:
        # Insert before the stretch spacer at the end
        bar = self.verticalScrollBar()
        follow = bar.maximum() - bar.value() <= 48
        count = self._layout.count()
        self._layout.insertWidget(count - 1, bubble)
        if animate and not self._reduced_motion:
            effect = QGraphicsOpacityEffect(bubble)
            bubble.setGraphicsEffect(effect)
            effect.setOpacity(0.0)
            fade = QPropertyAnimation(effect, b"opacity", bubble)
            fade.setDuration(220)
            fade.setStartValue(0.0)
            fade.setEndValue(1.0)
            fade.setEasingCurve(QEasingCurve.Type.OutCubic)
            bubble._fade = fade
            fade.start()
        if follow:
            QTimer.singleShot(0, self._scroll_to_bottom)

    def scroll_if_near_bottom(self) -> None:
        bar = self.verticalScrollBar()
        if bar.maximum() - bar.value() <= 48:
            QTimer.singleShot(0, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        sb = self.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())


# ─── Thinking indicator ──────────────────────────────────────────────────────

class ThinkingDots(QLabel):
    """Animated '…' dots shown while Joe is processing."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self.setStyleSheet(
            f"color: {theme.TEXT_DIM}; font-size: 13px; padding-left: 14px;"
        )
        self._dots = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        self._dots = 0
        self._timer.start(420)
        self.setText("Joe is thinking.")
        self.show()

    def stop(self) -> None:
        self._timer.stop()
        self.setText("")
        self.hide()

    def _tick(self) -> None:
        self._dots = (self._dots + 1) % 4
        self.setText("Joe is thinking" + "." * (self._dots + 1))


# ─── Main Chat Window ────────────────────────────────────────────────────────

class ChatWindow(QWidget):
    """Persistent cyberpunk chat panel.

    Signals
    -------
    command_entered : str
        User submitted a message (typed text).
    wake_requested :
        Mic button clicked; caller wires this to machine.wake().
    close_requested :
        User closed the chat panel.
    """

    command_entered = pyqtSignal(str)
    wake_requested = pyqtSignal()
    close_requested = pyqtSignal()
    tts_toggled = pyqtSignal(bool)

    _GAP = 14  # gap between this panel and the hologram window

    def __init__(self, parent: QWidget | None = None, *, reduced_motion: bool = False) -> None:
        super().__init__(parent)
        self._reduced_motion = reduced_motion
        self._drag_offset: QPoint | None = None
        self._anchor: QRect = QRect()
        self._mic_active = False
        self._tts_enabled = True
        self._live_user_bubble: MessageBubble | None = None
        self._live_ana_bubble: MessageBubble | None = None
        self._ana_full_text = ""
        self._ana_type_idx = 0
        self._ana_type_timer = QTimer(self)
        self._ana_type_timer.setInterval(20)
        self._ana_type_timer.timeout.connect(self._tick_ana_typewriter)

        # Window flags: frameless, always-on-top, doesn't steal focus
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setWindowTitle("Chat – Joe")
        self.setMinimumWidth(WINDOW_WIDTH)
        self.setMaximumWidth(WINDOW_WIDTH)
        self.setMinimumHeight(WINDOW_MIN_HEIGHT)
        self.setMaximumHeight(WINDOW_MAX_HEIGHT)

        self._build_ui()
        self.resize(WINDOW_WIDTH, WINDOW_MIN_HEIGHT)

    # ── UI construction ──────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        """Construct all child widgets."""
        # Root container with the glassmorphic border
        root = QWidget(self)
        root.setObjectName("chatRoot")
        root.setStyleSheet(
            f"""
            QWidget#chatRoot {{
                background: {theme.BACKGROUND};
                border: 2px solid {theme.BORDER};
                border-radius: 14px;
            }}
            """
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── Header bar ──────────────────────────────────────────────────────
        header = QWidget(root)
        header.setObjectName("chatHeader")
        header.setFixedHeight(HEADER_HEIGHT)
        header.setStyleSheet(
            f"""
            QWidget#chatHeader {{
                background: {theme.OBSIDIAN_HEADER};
                border-bottom: 1px solid {theme.BORDER};
                border-top-left-radius: 12px;
                border-top-right-radius: 12px;
            }}
            """
        )
        h_row = QHBoxLayout(header)
        h_row.setContentsMargins(14, 0, 8, 0)
        h_row.setSpacing(8)

        dot = QLabel("●", header)
        dot.setStyleSheet(f"color: {theme.ACCENT}; font-size: 9px;")
        title = QLabel("JOE", header)
        title.setStyleSheet(
            f"color: {theme.TEXT}; font-size: 12px; font-weight: bold; letter-spacing: 2px;"
        )

        # TTS toggle
        self._tts_btn = QPushButton("TTS", header)
        self._tts_btn.setFixedSize(36, 24)
        self._tts_btn.setToolTip("Toggle voice replies")
        self._tts_btn.setStyleSheet(self._icon_btn_style(active=True))
        self._tts_btn.clicked.connect(self._toggle_tts)

        # Close button
        close_btn = QPushButton("✕", header)
        close_btn.setFixedSize(26, 26)
        close_btn.setToolTip("Hide chat")
        close_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {theme.TEXT_DIM}; "
            f"border: none; font-size: 13px; border-radius: 13px; }}"
            f"QPushButton:hover {{ color: {theme.ACCENT}; }}"
        )
        close_btn.clicked.connect(self._on_close)

        h_row.addWidget(dot)
        h_row.addWidget(title)
        h_row.addStretch(1)
        h_row.addWidget(self._tts_btn)
        h_row.addWidget(close_btn)
        layout.addWidget(header)

        # ── Empty-state quick suggestions ────────────────────────────────────
        self._quick_bar = QWidget(root)
        self._quick_bar.setStyleSheet("background: transparent;")
        q_row = QHBoxLayout(self._quick_bar)
        q_row.setContentsMargins(10, 8, 10, 2)
        q_row.setSpacing(6)
        for label, prompt in (
            ("System", "system status"),
            ("Forensics", "process audit"),
            ("Organize", "organize downloads"),
        ):
            chip = QPushButton(label, self._quick_bar)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setStyleSheet(
                f"QPushButton {{ background: {theme.OBSIDIAN_CARD}; color: {theme.TEXT_DIM}; "
                f"border: 1px solid {theme.BORDER_SUBTLE}; border-radius: 10px; "
                f"padding: 4px 10px; font-size: 11px; }}"
                f"QPushButton:hover {{ color: {theme.TEXT}; border-color: {theme.ACCENT}; "
                f"background: {theme.OBSIDIAN_USER}; }}"
            )
            chip.clicked.connect(lambda _c=False, p=prompt: self._submit_quick(p))
            q_row.addWidget(chip)
        q_row.addStretch(1)
        layout.addWidget(self._quick_bar)

        # ── Scroll area ──────────────────────────────────────────────────────
        self._scroll = ChatScrollArea(root, reduced_motion=self._reduced_motion)
        layout.addWidget(self._scroll, 1)

        # ── Thinking indicator ───────────────────────────────────────────────
        self._thinking = ThinkingDots(root)
        self._thinking.hide()
        layout.addWidget(self._thinking)

        # ── Input row ────────────────────────────────────────────────────────
        input_bar = QWidget(root)
        input_bar.setObjectName("chatInputBar")
        input_bar.setFixedHeight(INPUT_HEIGHT + 10)
        input_bar.setStyleSheet(
            f"""
            QWidget#chatInputBar {{
                background: {theme.OBSIDIAN_HEADER};
                border-top: 1px solid {theme.BORDER_SUBTLE};
                border-bottom-left-radius: 12px;
                border-bottom-right-radius: 12px;
            }}
            """
        )
        input_row = QHBoxLayout(input_bar)
        input_row.setContentsMargins(8, 5, 8, 5)
        input_row.setSpacing(6)

        # Mic button
        self._mic_btn = QPushButton("MIC", input_bar)
        self._mic_btn.setFixedSize(44, INPUT_HEIGHT)
        self._mic_btn.setToolTip("Speak (or press F9)")
        self._mic_btn.setStyleSheet(self._mic_btn_style(active=False))
        self._mic_btn.clicked.connect(self.wake_requested.emit)

        # Text input
        self._edit = QLineEdit(input_bar)
        self._edit.setPlaceholderText("Ask Joe anything...")
        self._edit.setStyleSheet(
            f"""
            QLineEdit {{
                background: {theme.OBSIDIAN_CARD};
                color: {theme.TEXT};
                border: 1px solid {theme.BORDER_SUBTLE};
                border-radius: 8px;
                padding: 7px 10px;
                font-size: 13px;
                selection-background-color: {theme.BORDER};
                selection-color: {theme.TEXT};
            }}
            QLineEdit:focus {{
                border: 1px solid {theme.ACCENT};
            }}
            """
        )
        self._edit.returnPressed.connect(self._submit)

        # Send button
        send_btn = QPushButton("➤", input_bar)
        send_btn.setFixedSize(INPUT_HEIGHT, INPUT_HEIGHT)
        send_btn.setToolTip("Send")
        send_btn.setStyleSheet(self._icon_btn_style(active=True))
        send_btn.clicked.connect(self._submit)

        input_row.addWidget(self._mic_btn)
        input_row.addWidget(self._edit, 1)
        input_row.addWidget(send_btn)
        layout.addWidget(input_bar)

    # ── Style helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _icon_btn_style(active: bool = True) -> str:
        bg = theme.OBSIDIAN_USER if active else theme.OBSIDIAN_CARD
        border = theme.BORDER if active else theme.BORDER_SUBTLE
        text = theme.TEXT if active else theme.TEXT_DIM
        return (
            f"QPushButton {{ background: {bg}; color: {text}; "
            f"border: 1px solid {border}; border-radius: 8px; font-size: 11px; font-weight: bold; }}"
            f"QPushButton:hover {{ background: {theme.BORDER}; color: {theme.TEXT}; }}"
            f"QPushButton:pressed {{ background: {theme.ACCENT}; }}"
        )

    @staticmethod
    def _mic_btn_style(active: bool) -> str:
        if active:
            return (
                f"QPushButton {{ background: {theme.BORDER}; color: {theme.TEXT}; "
                f"border: 2px solid {theme.ACCENT}; border-radius: 8px; font-size: 11px; font-weight: bold; }}"
            )
        return (
            f"QPushButton {{ background: {theme.OBSIDIAN_CARD}; color: {theme.ACCENT}; "
            f"border: 1px solid {theme.BORDER}; border-radius: 8px; font-size: 11px; font-weight: bold; }}"
            f"QPushButton:hover {{ background: {theme.OBSIDIAN_USER}; color: {theme.TEXT}; }}"
            f"QPushButton:pressed {{ background: {theme.ACCENT}; color: {theme.BACKGROUND}; }}"
        )

    # ── Public API ───────────────────────────────────────────────────────────

    def set_user_speaking(self, active: bool, level: float = 0.0) -> None:
        """Show/update live writing bubble while the user is speaking."""
        if not active:
            if self._live_user_bubble is not None:
                self._live_user_bubble.hide()
                self._live_user_bubble.deleteLater()
                self._live_user_bubble = None
            return
        bars = max(1, min(6, int(level * 6) + 1))
        meter = "▮" * bars + "▯" * (6 - bars)
        msg = f"Listening... {meter}"
        if self._live_user_bubble is None:
            ts = datetime.now().strftime("%H:%M")
            self._live_user_bubble = MessageBubble(msg, is_user=True, timestamp=ts)
            self._scroll.add_bubble(self._live_user_bubble)
            self._quick_bar.hide()
        else:
            self._live_user_bubble.set_text(msg)

    def set_user_transcribing(self) -> None:
        if self._live_user_bubble is not None:
            self._live_user_bubble.set_text("Transcribing...")

    def append_user(self, text: str) -> None:
        """Add or finalize a user message bubble in the conversation history."""
        if not text:
            return
        self._quick_bar.hide()
        if self._live_user_bubble is not None:
            self._live_user_bubble.set_text(text)
            self._live_user_bubble = None
            return
        ts = datetime.now().strftime("%H:%M")
        bubble = MessageBubble(text, is_user=True, timestamp=ts)
        self._scroll.add_bubble(bubble)

    def load_history(self, records) -> None:
        """Populate recent persisted messages on startup without typewriter animation."""
        for rec in records:
            text = getattr(rec, "text", "") or ""
            if not text:
                continue
            self._quick_bar.hide()
            ts_raw = str(getattr(rec, "timestamp", "") or "")
            ts = ts_raw[11:16] if len(ts_raw) >= 16 else ts_raw
            role = str(getattr(rec, "role", "user") or "user")
            emotion = str(getattr(rec, "emotion", "warm") or "warm")
            bubble = MessageBubble(text, is_user=(role == "user"), emotion=emotion, timestamp=ts)
            self._scroll.add_bubble(bubble, animate=False)

    def append_ana(self, text: str, emotion: str = "warm") -> None:
        """Stream a Joe reply bubble with live typewriter animation."""
        if not text:
            return
        self._quick_bar.hide()
        self._ana_type_timer.stop()
        if self._live_ana_bubble is not None:
            self._live_ana_bubble.set_text(self._ana_full_text)
            self._live_ana_bubble = None
        ts = datetime.now().strftime("%H:%M")
        self._thinking.stop()
        if len(text) > 12 and not self._reduced_motion:
            self._ana_full_text = text
            self._ana_type_idx = 3
            self._live_ana_bubble = MessageBubble(text[:3], is_user=False, emotion=emotion, timestamp=ts)
            self._scroll.add_bubble(self._live_ana_bubble)
            self._ana_type_timer.start()
        else:
            self._live_ana_bubble = None
            bubble = MessageBubble(text, is_user=False, emotion=emotion, timestamp=ts)
            self._scroll.add_bubble(bubble)

    def _tick_ana_typewriter(self) -> None:
        if self._live_ana_bubble is None or self._ana_type_idx >= len(self._ana_full_text):
            self._ana_type_timer.stop()
            self._live_ana_bubble = None
            return
        step = max(2, len(self._ana_full_text) // 45)
        self._ana_type_idx = min(len(self._ana_full_text), self._ana_type_idx + step)
        self._scroll.scroll_if_near_bottom()
        self._live_ana_bubble.set_text(self._ana_full_text[: self._ana_type_idx])

    def set_thinking(self, thinking: bool) -> None:
        """Show/hide the animated 'Joe is thinking…' indicator."""
        if thinking:
            self._thinking.start()
        else:
            self._thinking.stop()

    def set_mic_active(self, active: bool) -> None:
        """Light up the mic button while Joe is in LISTENING state."""
        self._mic_active = active
        self._mic_btn.setStyleSheet(self._mic_btn_style(active=active))
        self._mic_btn.setEnabled(not active)

    def set_tts_enabled(self, enabled: bool) -> None:
        """Sync the speaker toggle with the app-level TTS setting."""
        self._tts_enabled = enabled
        self._tts_btn.setText("TTS" if enabled else "MUTE")
        self._tts_btn.setStyleSheet(self._icon_btn_style(active=enabled))

    @property
    def tts_enabled(self) -> bool:
        return self._tts_enabled

    def set_anchor(self, rect: QRect) -> None:
        """Position the chat window to the left of the hologram."""
        self._anchor = rect
        self._reposition()

    # ── Positioning ──────────────────────────────────────────────────────────

    def _reposition(self) -> None:
        if self._anchor.isNull() or not self.isVisible():
            return
        x = self._anchor.left() - self.width() - self._GAP
        y = self._anchor.bottom() - self.height()

        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            # Flip to the right of the hologram if no room on the left
            if x < area.left():
                x = self._anchor.right() + self._GAP
            x = min(max(x, area.left()), max(area.left(), area.right() - self.width() + 1))
            y = min(max(y, area.top()), max(area.top(), area.bottom() - self.height() + 1))
        self.move(x, y)

    def show(self) -> None:
        super().show()
        self.raise_()
        self._reposition()
        self._edit.setFocus()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._reposition()

    # ── Drag to move ─────────────────────────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self._anchor = QRect()  # detach from anchor after user moves it
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None
        event.accept()

    # ── Internal actions ─────────────────────────────────────────────────────

    def _submit(self) -> None:
        text = self._edit.text().strip()
        if not text:
            return
        self._edit.clear()
        self._quick_bar.hide()
        self.command_entered.emit(text)

    def _submit_quick(self, prompt: str) -> None:
        self._quick_bar.hide()
        self.command_entered.emit(prompt)

    def _on_close(self) -> None:
        self.hide()
        self.close_requested.emit()

    def _toggle_tts(self) -> None:
        self._tts_enabled = not self._tts_enabled
        self._tts_btn.setText("TTS" if self._tts_enabled else "MUTE")
        self._tts_btn.setStyleSheet(self._icon_btn_style(active=self._tts_enabled))
        log.info("Chat TTS %s", "on" if self._tts_enabled else "off")
        self.tts_toggled.emit(self._tts_enabled)
