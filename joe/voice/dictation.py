"""Real-time voice-to-text dictation mode ('Joe you write for me')."""

from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from joe.voice.text_input import enter, foreground


def paste_text_to_focused_window(text: str) -> bool:
    return enter(text, foreground())


class DictationController(QObject):
    """Manages continuous voice-to-text dictation into the active window."""

    state_changed = pyqtSignal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._active = False
        self._voice_listener = None
        self._target = None
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.timeout.connect(self._restart_capture)

    def _restart_capture(self) -> None:
        if (
            self._active
            and self._voice_listener is not None
            and self._voice_listener.enabled
        ):
            self._voice_listener.start_capture()

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> None:
        if not self._active:
            self._target = foreground()
            self._active = True
            self.state_changed.emit(True)

    def stop(self) -> None:
        self._restart_timer.stop()
        self._target = None
        if self._active:
            self._active = False
            self.state_changed.emit(False)

    def handle_transcript(self, text: str, voice_listener) -> bool:
        """Process one dictated utterance. Returns True if dictation consumed it."""
        if not self._active:
            return False
        low = (text or "").strip().lower().strip(".!?")
        if low in {"stop writing", "stop typing", "stop dictation", "joe stop writing"}:
            self.stop()
            return False  # let caller announce stop
        if self._target is None:
            self._target = foreground()
        if not enter(text.strip() + " ", self._target):
            self.stop()
            return True
        self._voice_listener = voice_listener
        if voice_listener is not None and voice_listener.enabled:
            self._restart_timer.start(150)
        return True
