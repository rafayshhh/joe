"""First-launch profile onboarding overlay for Joe."""

from __future__ import annotations

import logging

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from joe.ui import theme

log = logging.getLogger(__name__)

ONBOARDING_QUESTIONS: tuple[tuple[str, str, str], ...] = (
    (
        "name",
        "YOUR NAME",
        "Hey... I'm Joe. What should I call you?",
    ),
    (
        "age",
        "YOUR AGE",
        "Good to meet you. How old are you?",
    ),
    (
        "country",
        "LOCATION",
        "Where are you based—country or city?",
    ),
    (
        "parents",
        "FAMILY",
        "What are your parents' names?",
    ),
    (
        "interests",
        "INTERESTS",
        "What do you usually work on or enjoy?",
    ),
)

_STYLE = f"""
QWidget#onboardRoot {{
    background: {theme.BACKGROUND};
    border: 2px solid {theme.BORDER};
    border-radius: 14px;
}}
QLabel#onboardTag {{
    color: {theme.ACCENT};
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 10px;
    font-weight: bold;
    letter-spacing: 2px;
}}
QLabel#onboardPrompt {{
    color: {theme.TEXT};
    font-size: 15px;
}}
QLabel#onboardStep {{
    color: {theme.TEXT_DIM};
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 10px;
}}
QLineEdit#onboardInput {{
    background: {theme.OBSIDIAN_CARD};
    color: {theme.TEXT};
    border: 1px solid {theme.BORDER};
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 13px;
}}
QPushButton#onboardBtn {{
    background: {theme.OBSIDIAN_USER};
    color: {theme.TEXT};
    border: 1px solid {theme.BORDER};
    border-radius: 8px;
    padding: 8px 14px;
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 12px;
}}
QPushButton#onboardBtn:hover {{
    background: {theme.BORDER};
    color: {theme.TEXT};
}}
"""


class OnboardingWindow(QWidget):
    """Interactive Sci-Fi onboarding where Joe speaks and learns the user's basics."""

    speak_question = pyqtSignal(str)
    voice_requested = pyqtSignal()
    completed = pyqtSignal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._step = 0
        self._answers: dict[str, str] = {}

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Joe Setup")
        self.setFixedSize(460, 230)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        root = QWidget(self)
        root.setObjectName("onboardRoot")
        root.setStyleSheet(_STYLE)
        outer.addWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        top = QHBoxLayout()
        self._tag = QLabel("WELCOME", root)
        self._tag.setObjectName("onboardTag")
        self._step_lbl = QLabel("1 / 5", root)
        self._step_lbl.setObjectName("onboardStep")
        top.addWidget(self._tag)
        top.addStretch(1)
        top.addWidget(self._step_lbl)
        layout.addLayout(top)

        self._prompt = QLabel("", root)
        self._prompt.setObjectName("onboardPrompt")
        self._prompt.setWordWrap(True)
        layout.addWidget(self._prompt, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._mic_btn = QPushButton("Mic", root)
        self._mic_btn.setObjectName("onboardBtn")
        self._mic_btn.setToolTip("Answer by voice")
        self._mic_btn.clicked.connect(self.voice_requested.emit)

        self._input = QLineEdit(root)
        self._input.setObjectName("onboardInput")
        self._input.setPlaceholderText("Type or speak your answer...")
        self._input.returnPressed.connect(self._submit_current)

        next_btn = QPushButton("Next", root)
        next_btn.setObjectName("onboardBtn")
        next_btn.clicked.connect(self._submit_current)

        row.addWidget(self._mic_btn)
        row.addWidget(self._input, 1)
        row.addWidget(next_btn)
        layout.addLayout(row)

    def start(self) -> None:
        self._step = 0
        self._answers = {}
        self._center()
        self.show()
        self.raise_()
        self.activateWindow()
        self._show_step()

    def receive_voice_answer(self, text: str) -> None:
        """Accept a spoken answer while onboarding is active."""
        if not self.isVisible():
            return
        self._input.setText(text)
        self._submit_current()

    def _show_step(self) -> None:
        if self._step >= len(ONBOARDING_QUESTIONS):
            self.hide()
            self.completed.emit(dict(self._answers))
            return
        _key, tag, question = ONBOARDING_QUESTIONS[self._step]
        self._tag.setText(tag)
        self._step_lbl.setText(f"{self._step + 1} / {len(ONBOARDING_QUESTIONS)}")
        self._prompt.setText(question)
        self._input.clear()
        self._input.setFocus()
        if not hasattr(self, "_speak_timer"):
            self._speak_timer = QTimer(self)
            self._speak_timer.setSingleShot(True)
        self._speak_timer.stop()
        try:
            self._speak_timer.timeout.disconnect()
        except TypeError:
            pass
        self._speak_timer.timeout.connect(lambda q=question: self.speak_question.emit(q))
        self._speak_timer.start(150)

    def _submit_current(self) -> None:
        if self._step >= len(ONBOARDING_QUESTIONS):
            return
        val = self._input.text().strip()
        if not val:
            return
        if hasattr(self, "_speak_timer"):
            self._speak_timer.stop()
        key, _tag, _question = ONBOARDING_QUESTIONS[self._step]
        self._answers[key] = val
        self._step += 1
        self._show_step()

    def hideEvent(self, event) -> None:
        if hasattr(self, "_speak_timer"):
            self._speak_timer.stop()
        super().hideEvent(event)

    def _center(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.move(
            geo.center().x() - self.width() // 2,
            geo.center().y() - self.height() // 2,
        )
