"""Runs the wake word detector on a background thread.

The microphone can only be read by one stream at a time, so this listener and
the command recorder must take turns: `pause()` closes the stream and
`resume()` reopens it. Joe pauses it the moment he leaves SLEEPING, which is
also what stops Joe hearing his own command being recorded.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque

from PyQt6.QtCore import QMetaObject, QObject, Qt, pyqtSignal, pyqtSlot

from joe.core.config import Config
from joe.voice.gain import StreamingGain
from joe.voice.speech import (
    NoMicrophoneError,
    open_rate_for_device,
    portaudio_lock,
    resample_int16,
    resolve_device,
    sounddevice,
)
from joe.voice.wakeword import FRAME_MS, WakeWordDetector, build_detector

log = logging.getLogger(__name__)

POLL_S = 0.05  # how often the paused loop re-checks


class WakeWordListener(QObject):
    """Emits `detected` whenever the wake word is heard while running."""

    _detection = pyqtSignal(int, bool)
    detected = pyqtSignal()
    barge_in_detected = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(
        self,
        config: Config,
        detector: WakeWordDetector | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._settings = config.wake_word
        self._detector = detector or build_detector(config.wake_word, config.voice)
        self._gain = StreamingGain(config.audio)

        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._active = threading.Event()  # set means "listen now"
        self._stream_closed = threading.Event()
        self._stream_closed.set()
        self._muted = False
        self._barge_in = False
        self._no_mic = False
        self._no_mic_until: float = 0.0  # monotonic time after which we retry mic detection
        self._capture_rate = self._detector.sample_rate
        self._capture_samples = self._detector.frame_samples
        self._last_fired = {False: float("-inf"), True: float("-inf")}
        self._epoch = 0
        self._detection.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self._state_lock = threading.Lock()
        self._errors: list[str] = []
        self._errors_lock = threading.Lock()

    # Control

    @property
    def enabled(self) -> bool:
        return self._settings.enabled and self._config.voice.enabled

    @property
    def muted(self) -> bool:
        return self._muted

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the listening thread. Idle until `resume` is called."""
        if not self.enabled or self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="joe-wakeword", daemon=True)
        self._thread.start()
        log.info("Wake word thread started")

    def resume(self) -> None:
        """Listen for the wake word (called when Joe goes to sleep)."""
        # Allow retry if mic previously failed but enough time has passed (hot-plug support).
        if self._no_mic and self._no_mic_until > 0.0 and time.monotonic() >= self._no_mic_until:
            self._no_mic = False
            log.info("Retrying microphone detection for wake word listener")
        if not self.enabled or self._muted or self._no_mic:
            return
        if not self.running:
            self.start()
        self._active.set()

    def pause(self) -> None:
        """Stop reading the microphone, freeing it for command recording."""
        with self._state_lock:
            self._active.clear()
            self._epoch += 1

    def wait_until_paused(self, timeout_s: float = 0.5) -> bool:
        """Wait until the wake-word input stream is closed (call off the UI thread)."""
        return self._stream_closed.wait(timeout=max(0.0, timeout_s))

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        log.info("Microphone %s", "muted" if muted else "unmuted")
        if muted:
            self.pause()

    def set_barge_in(self, active: bool) -> None:
        """When True, detections emit `barge_in_detected` instead of `detected`."""
        with self._state_lock:
            if self._barge_in != active:
                self._epoch += 1
                self._barge_in = active
                if hasattr(self._detector, "set_barge_in"):
                    self._detector.set_barge_in(active)

    def stop(self) -> None:
        self._stop.set()
        self.pause()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
            if not thread.is_alive():
                self._thread = None
        else:
            self._thread = None

    # Thread body

    def _loop(self) -> None:
        sd = sounddevice()
        port_audio_err = getattr(sd, "PortAudioError", OSError)
        stream = None
        last_epoch = None
        # Retain about a quarter second locally. Soft initial sounds often
        # precede the threshold crossing, especially during interruption.
        onset = deque(maxlen=8)
        speech_tail_until = 0.0
        try:
            while not self._stop.is_set():
                if not self._active.is_set():
                    stream = self._close(stream)
                    onset.clear()
                    speech_tail_until = 0.0
                    time.sleep(POLL_S)
                    continue

                if stream is None:
                    try:
                        stream = self._open_stream(sd)
                    except (OSError, port_audio_err) as exc:
                        log.warning("Wake word stream open failed, retrying shortly: %s", exc)
                        _reset_portaudio(sd)
                        time.sleep(0.5)
                        continue
                    if stream is None:
                        return  # no microphone, nothing to wait for

                with self._state_lock:
                    epoch, interrupt = self._epoch, self._barge_in
                if epoch != last_epoch:
                    onset.clear()
                    speech_tail_until = 0.0
                    if hasattr(self._detector, "reset"):
                        self._detector.reset()
                    last_epoch = epoch
                try:
                    frame, overflowed = stream.read(self._capture_samples)
                except (OSError, port_audio_err) as exc:
                    log.warning("Wake word stream read error, reopening: %s", exc)
                    stream = self._close(stream)
                    onset.clear()
                    last_epoch = None
                    _reset_portaudio(sd)
                    time.sleep(0.5)
                    continue
                if overflowed:
                    log.debug("Input overflow while waiting for the wake word")
                with self._state_lock:
                    if not self._active.is_set() or self._epoch != epoch:
                        onset.clear()
                        continue  # discard audio read across a mode change

                raw = resample_int16(
                    frame.reshape(-1), self._capture_rate, self._detector.sample_rate
                )
                gained, stats = self._gain.apply(raw)
                min_rms = 0.012 if interrupt else 0.004
                now = time.monotonic()
                if stats.rms_after >= min_rms:
                    speech_tail_until = now + 1.2
                if now > speech_tail_until:
                    onset.append(gained.copy())
                    continue
                # Feed the onset once, then stream through the quiet tail so
                # the decoder can finalize. Never reuse frames after a hit.
                detected = False
                while onset and not detected:
                    detected = self._detector.process(onset.popleft())
                if detected or self._detector.process(gained):
                    onset.clear()
                    log.info(
                        "Wake word level before gain peak=%.4f rms=%.4f after peak=%.4f rms=%.4f gain=%.2f",
                        stats.peak_before,
                        stats.rms_before,
                        stats.peak_after,
                        stats.rms_after,
                        stats.gain,
                    )
                    speech_tail_until = 0.0
                    self._detection.emit(epoch, interrupt)
        except Exception as exc:
            log.exception("Wake word listener stopped")
            self._report(f"wake word error: {exc}")
        finally:
            self._close(stream)
            self._detector.close()

    def _open_stream(self, sd):
        self._stream_closed.clear()
        try:
            chosen = self._config.audio.input_device
            if chosen is None:
                chosen = self._config.voice.input_device
            device = resolve_device(chosen)
        except NoMicrophoneError:
            self._stream_closed.set()
            self._no_mic = True
            self._no_mic_until = time.monotonic() + 30.0  # retry after 30 s (hot-plug)
            log.warning("No microphone, wake word detection is off")
            self._report("no microphone found, type instead")
            return None

        self._gain = StreamingGain(self._config.audio)
        self._detector.prepare()
        self._detector.reset()
        target_rate = self._detector.sample_rate
        with portaudio_lock:
            self._capture_rate = open_rate_for_device(sd, device, target_rate, channels=1)
            self._capture_samples = max(1, round(self._capture_rate * FRAME_MS / 1000))
            stream = sd.InputStream(
                samplerate=self._capture_rate,
                channels=1,
                dtype="int16",
                blocksize=self._capture_samples,
                device=device,
            )
            stream.start()
        if self._stop.is_set() or not self._active.is_set():
            self._close(stream)
            return None
        log.info(
            "Listening for the wake word (device=%s capture_rate=%d)",
            device,
            self._capture_rate,
        )
        return stream

    def _close(self, stream):
        if stream is not None:
            with portaudio_lock:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    log.exception("Could not close the wake word stream")
        self._stream_closed.set()

    @pyqtSlot(int, bool)
    def _deliver(self, epoch: int, interrupt: bool) -> None:
        """Reject stale audio on the UI thread, before spending the cooldown."""
        with self._state_lock:
            if (epoch != self._epoch or interrupt != self._barge_in or self._muted
                    or self._stop.is_set() or not self._active.is_set()):
                return
            now = time.monotonic()
            if now - self._last_fired[interrupt] < self._settings.cooldown_s:
                return
            self._last_fired[interrupt] = now
        if interrupt:
            self.barge_in_detected.emit()
        else:
            self.detected.emit()

    def _report(self, message: str) -> None:
        if self._stop.is_set():
            return
        with self._errors_lock:
            self._errors.append(message)
        try:
            QMetaObject.invokeMethod(self, "_emit_failed", Qt.ConnectionType.QueuedConnection)
        except RuntimeError:
            return

    @pyqtSlot()
    def _emit_failed(self) -> None:
        if self._stop.is_set():
            return
        with self._errors_lock:
            messages = self._errors[:]
            self._errors.clear()
        for message in messages:
            self.failed.emit(message)


def _reset_portaudio(sd) -> None:
    """Re-initialize PortAudio after a Windows driver/hot-plug error so default mic rebinds."""
    with portaudio_lock:
        try:
            if hasattr(sd, "_terminate") and hasattr(sd, "_initialize"):
                sd._terminate()
                sd._initialize()
        except Exception:
            log.debug("PortAudio re-init skipped")
