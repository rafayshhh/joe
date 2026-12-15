"""Microphone capture and offline speech recognition.

No Qt in this module: `SpeechEngine.listen_once` blocks and is driven from a
worker thread by `joe.voice.listener`.

Recognition uses vosk, which runs entirely offline on the CPU and downloads its
model on first use. The recorder uses a simple energy gate for voice activity:
it waits for speech to start, then stops after a run of quiet frames or when it
reaches the maximum length.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto

import numpy as np

from joe.core.config import AudioSettings, VoiceSettings
from joe.voice.gain import ActivityGate, apply_gain, peak_and_rms
from joe.voice.noise import reduce_noise

log = logging.getLogger(__name__)

FRAME_MS = 32  # length of one captured chunk


class NoMicrophoneError(RuntimeError):
    """Raised when the machine has no usable audio input device."""


_sd_lock = threading.Lock()
_sd_module = None
portaudio_lock = threading.RLock()


def sounddevice():
    """Return the sounddevice module, importing it once under a lock.

    Two threads importing it at the same moment can otherwise get hold of a
    half-initialised module and fail with "PortAudio not initialized".
    """
    global _sd_module
    with _sd_lock:
        if _sd_module is None:
            import sounddevice

            _sd_module = sounddevice
        return _sd_module


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    channels: int
    sample_rate: int
    host_api: str

    def describe(self) -> str:
        return f"[{self.index}] {self.name} ({self.host_api})"


def list_input_devices() -> list[InputDevice]:
    """Every device that can capture audio. Empty list means no microphone."""
    sd = sounddevice()

    devices: list[InputDevice] = []
    with portaudio_lock:
        raw_devices = sd.query_devices()
        for index, info in enumerate(raw_devices):
            if info["max_input_channels"] < 1:
                continue
            devices.append(
                InputDevice(
                    index=index,
                    name=str(info["name"]).strip(),
                    channels=int(info["max_input_channels"]),
                    sample_rate=int(info["default_samplerate"]),
                    host_api=str(sd.query_hostapis(info["hostapi"])["name"]),
                )
            )
    return devices


def resolve_device(setting: int | str | None) -> int | None:
    """Turn the configured device (index, name fragment or null) into an index."""
    devices = list_input_devices()
    if not devices:
        raise NoMicrophoneError("no audio input devices found")

    if setting is None or setting == "":
        return None  # let PortAudio use the default input
    if isinstance(setting, int):
        if any(d.index == setting for d in devices):
            return setting
        log.warning("Configured input_device %s is not an input device", setting)
        return None

    if "|" in str(setting):
        host_api, name = str(setting).split("|", 1)
        for device in devices:
            if device.host_api.casefold() == host_api.casefold() and device.name.casefold() == name.casefold():
                return device.index
        log.warning("Configured microphone %r is unavailable; using system default", setting)
        return None

    needle = str(setting).lower()
    for device in devices:
        if needle in device.name.lower():
            return device.index
    log.warning("No input device name contains %r", setting)
    return None


def open_rate_for_device(sd, device: int | None, target_rate: int, channels: int = 1) -> int:
    """Return `target_rate` if supported, else the first supported rate (e.g. 48000 for Bluetooth TWS)."""
    candidates: list[int] = [target_rate]
    try:
        info = sd.query_devices(device, "input") if device is not None else sd.query_devices(kind="input")
        default_sr = int(info.get("default_samplerate") or 0)
        if default_sr > 0:
            candidates.append(default_sr)
    except Exception as exc:
        log.debug("Could not query default sample rate for device %s: %s", device, exc)
    for fallback in (48000, 44100, 16000, 8000):
        if fallback not in candidates:
            candidates.append(fallback)

    for sr in candidates:
        try:
            sd.check_input_settings(device=device, samplerate=sr, channels=channels, dtype="int16")
            return sr
        except Exception as exc:
            log.debug("Sample rate %d unsupported on device %s: %s", sr, device, exc)
    return target_rate


def resample_int16(frame: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample mono int16 audio from `src_rate` to `dst_rate`."""
    if src_rate == dst_rate or frame.size == 0:
        return frame
    dst_len = max(1, round(frame.size * dst_rate / src_rate))
    x_old = np.linspace(0.0, 1.0, num=frame.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
    resampled = np.interp(x_new, x_old, frame.astype(np.float32))
    return np.clip(np.rint(resampled), -32768, 32767).astype(np.int16)


def describe_input(index: int | None) -> tuple[str, int | None]:
    """Name and index of the device a recording will actually use."""
    sd = sounddevice()
    try:
        if index is None:
            info = sd.query_devices(kind="input")
            return str(info["name"]).strip(), None
        info = sd.query_devices(index)
        return str(info["name"]).strip(), index
    except Exception as exc:
        log.warning("Could not name input device %s: %s", index, exc)
        return "unknown", index


class Decision(Enum):
    WAITING = auto()  # no speech yet
    SPEAKING = auto()  # collecting speech
    FINISHED = auto()  # trailing silence reached, we have audio
    TIMED_OUT = auto()  # nobody spoke in time


class VadSegmenter:
    """Energy-gate voice activity detection, kept separate so it is testable."""

    def __init__(
        self,
        settings: VoiceSettings,
        frame_ms: int = FRAME_MS,
        threshold: float | None = None,
        silence_ms: int | None = None,
    ) -> None:
        self._threshold = settings.vad_threshold if threshold is None else float(threshold)
        self._frame_ms = frame_ms
        effective_silence_ms = settings.silence_ms if silence_ms is None else silence_ms
        self._silence_frames_needed = max(1, round(effective_silence_ms / frame_ms))
        self._max_frames = max(1, round(settings.max_record_s * 1000 / frame_ms))
        self._start_frames_allowed = max(1, round(settings.speech_start_timeout_s * 1000 / frame_ms))

        self.started = False
        self._frames_seen = 0
        self._quiet_run = 0
        self._speech_frames = 0

    @staticmethod
    def rms(frame: np.ndarray) -> float:
        """Loudness of one frame, 0.0 to 1.0."""
        if frame.size == 0:
            return 0.0
        samples = frame.astype(np.float32) / 32768.0
        return float(np.sqrt(np.mean(np.square(samples))))

    def feed(self, frame: np.ndarray) -> Decision:
        return self.feed_activity(self.rms(frame) >= self._threshold)

    def feed_activity(self, loud: bool) -> Decision:
        self._frames_seen += 1
        if not self.started:
            if loud:
                self.started = True
                self._speech_frames = 1
                return Decision.SPEAKING
            if self._frames_seen >= self._start_frames_allowed:
                return Decision.TIMED_OUT
            return Decision.WAITING

        self._speech_frames += 1
        self._quiet_run = 0 if loud else self._quiet_run + 1

        if self._quiet_run >= self._silence_frames_needed:
            return Decision.FINISHED
        if self._speech_frames >= self._max_frames:
            log.info("Hit the maximum recording length")
            return Decision.FINISHED
        return Decision.SPEAKING


class Recorder:
    """Records one utterance from the microphone."""

    def __init__(self, settings: VoiceSettings, audio: AudioSettings | None = None) -> None:
        self._settings = settings
        self._audio = audio or AudioSettings()

    def record(
        self,
        cancelled: Callable[[], bool] | None = None,
        *,
        on_speech_started: Callable[[], None] | None = None,
        on_level: Callable[[float], None] | None = None,
    ) -> np.ndarray | None:
        """Capture one utterance. Returns gained int16 mono audio, or None if nothing was said."""
        sd = sounddevice()

        device = resolve_device(self._chosen_device())
        rate = self._settings.sample_rate
        capture_rate = open_rate_for_device(sd, device, rate, channels=1)
        capture_samples = max(1, round(capture_rate * FRAME_MS / 1000))
        active_threshold = self._audio.vad_threshold()
        segmenter = VadSegmenter(
            self._settings,
            threshold=active_threshold,
            silence_ms=round(self._audio.silence_end_seconds * 1000),
        )
        gate = ActivityGate(self._audio)
        chunks: list[np.ndarray] = []
        preroll_frames = max(gate.warmup_frames, round(self._audio.pre_roll_seconds * 1000 / FRAME_MS))
        preroll: deque[np.ndarray] = deque(maxlen=preroll_frames)
        started = False
        active_speech_frames = 0
        level_frames = 0

        name, index = describe_input(device)
        log.info("pipeline audio: device=%r index=%s rate=%d capture_rate=%d", name, index, rate, capture_rate)
        levels: list[float] = []
        port_audio_err = getattr(sd, "PortAudioError", OSError)
        try:
            with portaudio_lock:
                stream = sd.InputStream(
                    samplerate=capture_rate,
                    channels=1,
                    dtype="int16",
                    blocksize=capture_samples,
                    device=device,
                )
                stream.start()
        except port_audio_err as exc:
            raise NoMicrophoneError(f"Could not open microphone: {exc}") from exc

        try:
            while True:
                if cancelled is not None and cancelled():
                    log.info("Recording cancelled")
                    self._log_level(levels, name, index, rate, active_threshold)
                    return None

                try:
                    frame, overflowed = stream.read(capture_samples)
                except port_audio_err as exc:
                    raise NoMicrophoneError(f"Microphone disconnected: {exc}") from exc
                if overflowed:
                    log.debug("Input overflow while recording")
                frame = resample_int16(frame.reshape(-1), capture_rate, rate)
                rms_val = VadSegmenter.rms(frame)
                levels.append(rms_val)
                active = gate.update(rms_val, started)
                if active:
                    active_speech_frames += 1
                level_frames += 1
                if on_level is not None and level_frames % 3 == 0 and started:
                    on_level(min(1.0, rms_val / max(gate.threshold * 6.0, 0.02)) if active else 0.0)

                decision = segmenter.feed_activity(active)
                if decision is Decision.TIMED_OUT:
                    self._log_level(levels, name, index, rate, active_threshold)
                    log.info("No speech detected")
                    return None
                if decision is Decision.WAITING:
                    preroll.append(frame.copy())
                elif decision in (Decision.SPEAKING, Decision.FINISHED):
                    if not started:
                        chunks.extend(preroll)
                        started = True
                        if on_speech_started is not None:
                            on_speech_started()
                    chunks.append(frame.copy())
                if decision is Decision.FINISHED:
                    break
        finally:
            with portaudio_lock:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass

        self._log_level(levels, name, index, rate, active_threshold)
        if not chunks or active_speech_frames < 4:
            log.info("Discarding brief noise burst (%d active frames)", active_speech_frames)
            return None
        # Keep a little tail for final consonants while avoiding a long block of
        # silence in the cloud transcription request.
        tail_frames = max(1, round(0.16 * 1000 / FRAME_MS))
        trim_frames = max(0, segmenter._quiet_run - tail_frames)
        if trim_frames:
            chunks = chunks[:-trim_frames]
        raw = np.concatenate(chunks)
        raw_peak, _ = peak_and_rms(raw)
        if raw_peak < 1e-4:
            log.info("Discarding near-silent capture (raw_peak=%.6f)", raw_peak)
            return None
        # The pre-roll also contains the first syllable. Including it in the
        # room estimate would suppress gain on quiet, short replies.
        gained, stats = apply_gain(raw, gate.noise_floor, self._audio)
        log.info(
            "clip level before gain peak=%.4f rms=%.4f after gain peak=%.4f rms=%.4f gain=%.2f noise=%.4f",
            stats.peak_before,
            stats.rms_before,
            stats.peak_after,
            stats.rms_after,
            stats.gain,
            stats.noise_floor,
        )
        log.info("Captured %.2f seconds of audio", gained.size / rate)
        if self._audio.noise_reduction:
            return reduce_noise(gained, rate, sum(chunk.size for chunk in preroll))
        return gained

    def _chosen_device(self) -> int | str | None:
        if self._audio.input_device is not None:
            return self._audio.input_device
        return self._settings.input_device

    def _log_level(
        self,
        levels: list[float],
        name: str,
        index: int | None,
        rate: int,
        threshold: float | None = None,
    ) -> None:
        active_threshold = self._audio.vad_threshold() if threshold is None else threshold
        peak = max(levels) if levels else 0.0
        mean = sum(levels) / len(levels) if levels else 0.0
        log.info(
            "pipeline audio level: device=%r index=%s rate=%d peak=%.4f mean=%.4f threshold=%.4f",
            name,
            index,
            rate,
            peak,
            mean,
            active_threshold,
        )
        if peak * max(1, self._audio.max_gain) < active_threshold:
            log.warning(
                "Microphone level %.4f never reached the speech threshold %.4f",
                peak,
                active_threshold,
            )


_model_cache: dict[tuple[str, str], object] = {}
_model_lock = threading.Lock()


def load_vosk_model(name: str, language: str):
    """Load a vosk model, downloading it on first use and caching it.

    The wake word detector and the transcriber ask for the same model, and one
    copy in memory is plenty.
    """
    import vosk

    key = (name or "", language or "")
    with _model_lock:
        model = _model_cache.get(key)
        if model is not None:
            return model

        vosk.SetLogLevel(-1)  # keep vosk's own chatter out of our log
        log.info("Loading voice model %s", name or language)
        model = vosk.Model(model_name=name) if name else vosk.Model(lang=language)
        _model_cache[key] = model
        log.info("Voice model ready")
        return model


class VoskTranscriber:
    """Offline speech to text. The model is downloaded on first use."""

    def __init__(self, settings: VoiceSettings) -> None:
        self._settings = settings
        self._model = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        """Load (downloading if needed) the vosk model. Slow on first run."""
        if self._model is None:
            self._model = load_vosk_model(self._settings.model, self._settings.language)

    def transcribe(self, audio: np.ndarray, *, log_text: bool = True) -> str:
        import vosk

        self.load()
        recognizer = vosk.KaldiRecognizer(self._model, float(self._settings.sample_rate))
        recognizer.AcceptWaveform(audio.astype(np.int16).tobytes())
        result = json.loads(recognizer.FinalResult())
        text = str(result.get("text", "")).strip()
        if log_text:
            log.info("pipeline transcript: %r", text)
        else:
            log.info("pipeline transcript hidden (%d words)", len(text.split()))
        return text


class SpeechEngine:
    """Records one utterance and returns its text."""

    def __init__(self, settings: VoiceSettings, audio: AudioSettings | None = None) -> None:
        self._settings = settings
        self.recorder = Recorder(settings, audio)
        self.transcriber = VoskTranscriber(settings)

    @property
    def model_ready(self) -> bool:
        return self.transcriber.ready

    def prepare(self) -> None:
        self.transcriber.load()

    def listen_once(self, cancelled: Callable[[], bool] | None = None) -> str:
        """Record and transcribe one command. Empty string means nothing heard."""
        audio = self.recorder.record(cancelled)
        if audio is None:
            return ""
        if cancelled is not None and cancelled():
            return ""
        return self.transcriber.transcribe(audio)
