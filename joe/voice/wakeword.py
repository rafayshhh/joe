"""Always-on wake word detection.

`WakeWordDetector` is the seam: it takes fixed-size frames of 16-bit mono audio
and says whether the wake word just occurred. The vosk implementation below
decodes against a tiny grammar, which keeps the CPU cost low because the
decoder can only ever consider a handful of phrases.

A Porcupine implementation would subclass the same interface: `frame_samples`
becomes `porcupine.frame_length`, `prepare` creates the handle, and `process`
returns `porcupine.process(frame) >= 0`.
"""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod

import numpy as np

from joe.core.config import VoiceSettings, WakeWordSettings

log = logging.getLogger(__name__)

FRAME_MS = 32
UNKNOWN_TOKEN = "[unk]"  # lets the decoder say "that was not the wake word"

# "hey joe" and "joe" should not both need listing, so these lead-ins are
# stripped before a transcription is compared against the accepted variants.
LEAD_INS = ("hey", "ok", "okay", "yo", "hi", "hello")


class WakeWordDetector(ABC):
    """Frame-in, bool-out wake word detection."""

    @property
    @abstractmethod
    def sample_rate(self) -> int:
        """Audio rate the detector expects."""

    @property
    @abstractmethod
    def frame_samples(self) -> int:
        """How many samples each call to `process` wants."""

    @abstractmethod
    def prepare(self) -> None:
        """Load models. May be slow and may download on first run."""

    @abstractmethod
    def process(self, frame: np.ndarray) -> bool:
        """Feed one frame of int16 mono audio. True means the wake word fired."""

    def set_barge_in(self, active: bool) -> None:
        """Enable or disable barge-in-only phrases such as 'stop'."""

    def reset(self) -> None:
        """Forget any partially heard phrase."""

    def close(self) -> None:
        """Release resources."""


class VoskWakeWordDetector(WakeWordDetector):
    """Grammar-restricted vosk decoder listening only for the wake word."""

    def __init__(self, settings: WakeWordSettings, voice: VoiceSettings) -> None:
        self._settings = settings
        self._voice = voice
        self._recognizer = None
        self._barge_in = False
        self._variants = tuple(v.strip().lower() for v in settings.variants if v.strip())
        # Higher sensitivity means we accept a less confident match.
        self._min_confidence = min(0.95, max(0.05, 1.0 - settings.sensitivity))

    @property
    def sample_rate(self) -> int:
        return self._voice.sample_rate

    @property
    def frame_samples(self) -> int:
        return max(1, round(self.sample_rate * FRAME_MS / 1000))

    @property
    def ready(self) -> bool:
        return self._recognizer is not None

    def grammar(self) -> str:
        """The only phrases the decoder is allowed to return."""
        phrases = [*self._variants, "stop", "joe stop", UNKNOWN_TOKEN]
        return json.dumps(phrases)

    def prepare(self) -> None:
        if self._recognizer is not None:
            return
        import vosk

        from joe.voice.speech import load_vosk_model

        model = load_vosk_model(
            self._settings.model or self._voice.model,
            self._voice.language,
        )
        self._recognizer = vosk.KaldiRecognizer(model, float(self.sample_rate), self.grammar())
        self._recognizer.SetWords(True)  # we need per-word confidence
        log.info(
            "Wake word detector ready: variants=%s min_confidence=%.2f",
            list(self._variants),
            self._min_confidence,
        )

    def process(self, frame: np.ndarray) -> bool:
        if self._recognizer is None:
            self.prepare()

        finished = self._recognizer.AcceptWaveform(frame.astype(np.int16).tobytes())
        if not finished:
            return False

        result = json.loads(self._recognizer.Result())
        if self._is_wake_word(result):
            self.reset()
            return True
        return False

    def set_barge_in(self, active: bool) -> None:
        self._barge_in = bool(active)

    def _accepts(self, text: str) -> bool:
        if self._barge_in:
            return text in {"stop", "joe stop"}
        if text in self._variants:
            return True
        head, _, rest = text.partition(" ")
        return bool(rest) and head in LEAD_INS and rest in self._variants

    def _is_wake_word(self, result: dict) -> bool:
        text = str(result.get("text", "")).strip().lower()
        if not text or text == UNKNOWN_TOKEN:
            return False
        if not self._accepts(text):
            log.debug("No wake word")
            return False

        confidence = self._confidence(result)
        if confidence < (max(.88, self._min_confidence) if self._barge_in else self._min_confidence):
            log.info("Confidence %.2f is below %.2f", confidence, self._min_confidence)
            return False

        log.info("Wake word detected (confidence %.2f)", confidence)
        return True

    @staticmethod
    def _confidence(result: dict) -> float:
        """Lowest per-word confidence, or 0.0 when vosk reports none (treat as no match)."""
        words = result.get("result") or []
        scores = [float(w["conf"]) for w in words if "conf" in w]
        return min(scores) if scores else 0.0

    def reset(self) -> None:
        if self._recognizer is not None:
            self._recognizer.Reset()

    def close(self) -> None:
        if self._recognizer is not None:
            del self._recognizer  # release native KaldiRecognizer resource immediately
        self._recognizer = None


def build_detector(settings: WakeWordSettings, voice: VoiceSettings) -> WakeWordDetector:
    """Pick an implementation. Add "porcupine" here when a custom word is wanted."""
    engine = (settings.engine or "vosk").lower()
    if engine != "vosk":
        log.warning("Unknown wake word engine %r, using vosk", engine)
    return VoskWakeWordDetector(settings, voice)
