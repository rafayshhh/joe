"""Qt bridge for the speech engine.

Recording, model loading and transcription all happen on a worker thread. The
UI only ever sees signals, and those signals are always delivered on the UI
thread (every emission is bounced through a slot on this object).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from joe.core.config import Config
from joe.voice.cloud_stt import GroqTranscriber, is_hint_echo
from joe.voice.speech import NoMicrophoneError, SpeechEngine, list_input_devices

log = logging.getLogger(__name__)

LOADING_MESSAGE = "loading voice model..."
NO_MIC_MESSAGE = "no microphone found, type instead"
NOT_HEARD_MESSAGE = "I couldn't hear you"


class _Job(QRunnable):
    def __init__(self, fn) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        self._fn()


class VoiceListener(QObject):
    """Captures one spoken command per request."""

    model_loading = pyqtSignal()
    model_ready = pyqtSignal()
    speech_started = pyqtSignal()
    speech_level = pyqtSignal(float)
    transcribing = pyqtSignal()
    recognized = pyqtSignal(str)
    failed = pyqtSignal(str)

    # Emitted on the worker thread, forwarded by the slots below.
    _worker_model_loading = pyqtSignal()
    _worker_model_ready = pyqtSignal()
    _worker_speech_started = pyqtSignal()
    _worker_speech_level = pyqtSignal(float)
    _worker_transcribing = pyqtSignal()
    _worker_recognized = pyqtSignal(str)
    _worker_failed = pyqtSignal(str)

    def __init__(
        self,
        config: Config,
        before_record: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._before_record = before_record
        self._engine = SpeechEngine(config.voice, config.audio)
        self._groq = GroqTranscriber(config)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)  # one microphone, one job at a time
        self._cancel_lock = threading.Lock()
        self._active_cancel: threading.Event | None = None
        self._shutting_down = False
        self._busy = threading.Lock()
        self._avail_lock = threading.Lock()
        self._available: bool | None = None
        self._available_checked_at: float = 0.0  # monotonic time of last check

        # Workers emit the private signals. Because these slots are methods of
        # self (which lives on the UI thread), Qt queues them, so the public
        # signals are always emitted on the UI thread. Forwarding to
        # `signal.emit` instead of a real slot does not survive the thread hop.
        self._worker_model_loading.connect(self._forward_model_loading)
        self._worker_model_ready.connect(self._forward_model_ready)
        self._worker_speech_started.connect(self._forward_speech_started)
        self._worker_speech_level.connect(self._forward_speech_level)
        self._worker_transcribing.connect(self._forward_transcribing)
        self._worker_recognized.connect(self._forward_recognized)
        self._worker_failed.connect(self._forward_failed)

    @pyqtSlot()
    def _forward_model_loading(self) -> None:
        self.model_loading.emit()

    @pyqtSlot()
    def _forward_model_ready(self) -> None:
        self.model_ready.emit()

    @pyqtSlot()
    def _forward_speech_started(self) -> None:
        self.speech_started.emit()

    @pyqtSlot(float)
    def _forward_speech_level(self, level: float) -> None:
        self.speech_level.emit(level)

    @pyqtSlot()
    def _forward_transcribing(self) -> None:
        self.transcribing.emit()

    @pyqtSlot(str)
    def _forward_recognized(self, text: str) -> None:
        self.recognized.emit(text)

    @pyqtSlot(str)
    def _forward_failed(self, message: str) -> None:
        self.failed.emit(message)

    # State

    @property
    def enabled(self) -> bool:
        return self._config.voice.enabled

    def microphone_available(self) -> bool:
        """Cached check; re-queries PortAudio if mic was absent (hot-plug support)."""
        import time

        now = time.monotonic()
        with self._avail_lock:
            if self._available is False and now - self._available_checked_at < 30.0:
                return False
            if self._available is not None and self._available:
                return True
        try:
            found = bool(list_input_devices())
        except Exception:
            log.exception("Could not query audio devices")
            found = False
        with self._avail_lock:
            self._available = found
            self._available_checked_at = now
        if not found:
            log.warning("No microphone detected, voice input is off")
        return found

    # Jobs

    def _emit_safe(self, signal, *args) -> None:
        if self._shutting_down:
            return
        try:
            signal.emit(*args)
        except RuntimeError:
            log.debug("Discarding voice signal during shutdown")

    def preload(self) -> None:
        """Load the model in the background so the first wake is not slow."""
        if not self.enabled or self._shutting_down or not self.microphone_available():
            return
        self._pool.start(_Job(self._do_preload))

    def _do_preload(self) -> None:
        if self._engine.model_ready or self._shutting_down:
            return
        with self._busy:
            try:
                self._emit_safe(self._worker_model_loading)
                self._engine.prepare()
                self._emit_safe(self._worker_model_ready)
            except Exception as exc:
                log.exception("Could not load the voice model")
                self._emit_safe(self._worker_failed, f"voice model failed: {exc}")

    def start_capture(self) -> None:
        """Record and transcribe one command."""
        if not self.enabled or self._shutting_down:
            return
        if not self.microphone_available():
            self._emit_safe(self._worker_failed, NO_MIC_MESSAGE)
            return
        cancel_token = threading.Event()
        with self._cancel_lock:
            if self._active_cancel is not None:
                self._active_cancel.set()
            self._active_cancel = cancel_token
        self._pool.start(_Job(lambda: self._do_capture(cancel_token)))

    def _do_capture(self, cancel_token: threading.Event) -> None:
        with self._busy:
            try:
                if not self._engine.model_ready:
                    self._emit_safe(self._worker_model_loading)
                    self._engine.prepare()
                    self._emit_safe(self._worker_model_ready)

                if cancel_token.is_set() or self._shutting_down:
                    return

                if self._before_record is not None:
                    self._before_record()
                if cancel_token.is_set() or self._shutting_down:
                    return

                try:
                    audio = self._engine.recorder.record(
                        cancelled=cancel_token.is_set,
                        on_speech_started=lambda: self._emit_safe(self._worker_speech_started),
                        on_level=lambda lvl: self._emit_safe(self._worker_speech_level, lvl),
                    )
                except TypeError:
                    audio = self._engine.recorder.record(cancelled=cancel_token.is_set)
                if cancel_token.is_set() or self._shutting_down:
                    log.info("Discarding speech result, capture was cancelled")
                    return
                if audio is None:
                    self._emit_safe(self._worker_failed, NOT_HEARD_MESSAGE)
                    return

                self._emit_safe(self._worker_transcribing)
                text = self._transcribe(audio)
                if cancel_token.is_set() or self._shutting_down:
                    log.info("Discarding speech result, capture was cancelled")
                    return
                if not text:
                    self._emit_safe(self._worker_failed, NOT_HEARD_MESSAGE)
                    return
                self._emit_safe(self._worker_recognized, text)
            except NoMicrophoneError:
                import time

                with self._avail_lock:
                    self._available = False
                    self._available_checked_at = time.monotonic()
                self._emit_safe(self._worker_failed, NO_MIC_MESSAGE)
            except Exception as exc:
                log.exception("Voice capture failed")
                self._emit_safe(self._worker_failed, f"voice error: {exc}")

    def _transcribe(self, audio) -> str:
        """Groq first when selected. Empty string means there was no command."""
        show = self._config.stt.log_transcripts
        if self._config.stt.provider == "groq":
            result = self._groq.transcribe(audio, self._config.voice.sample_rate)
            if result.text is not None:
                return result.text
            log.info("Falling back to local speech (%s)", result.reason)
        elif self._config.stt.provider != "local":
            log.warning("Unknown stt.provider %r, using local speech", self._config.stt.provider)

        text = self._engine.transcriber.transcribe(audio, log_text=show)
        if is_hint_echo(text, self._config.stt.prompt_phrases):
            log.info("Local transcript looked like the hint prompt, ignoring it")
            return ""
        return text

    def cancel(self) -> None:
        """Stop any capture in progress, e.g. because a command was typed."""
        with self._cancel_lock:
            if self._active_cancel is not None:
                self._active_cancel.set()

    def shutdown(self, timeout_ms: int = 3000) -> None:
        """Cancel and wait, so no worker outlives the objects it talks to."""
        self._shutting_down = True
        self.cancel()
        self._pool.waitForDone(timeout_ms)
