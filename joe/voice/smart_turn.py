"""Optional ONNX Silero VAD, Smart Turn v3 commit policy, and SentenceSegmenter."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

_ABBREV_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e)\.$", re.IGNORECASE)


class SmartTurnPolicy:
    """3-tier end-of-turn commit delay policy (complete / uncertain / incomplete)."""

    def __init__(
        self,
        *,
        complete_ms: int = 250,
        uncertain_ms: int = 900,
        incomplete_ms: int = 2500,
    ) -> None:
        self.complete_ms = complete_ms
        self.uncertain_ms = uncertain_ms
        self.incomplete_ms = incomplete_ms

    def commit_delay_ms(self, probability: float, transcript: str = "") -> int:
        if probability >= 0.5:
            return self.complete_ms
        if probability >= 0.15:
            if (transcript or "").strip().endswith(("?", "？")):
                return self.complete_ms
            return self.uncertain_ms
        return self.incomplete_ms


class SmartTurnDetector:
    """Optional ONNX Smart Turn v3 + Silero VAD wrapper with graceful fallback."""

    def __init__(self, model_path: Path | None = None) -> None:
        self._model_path = model_path
        self._session = None
        self.policy = SmartTurnPolicy()
        self._try_load()

    def _try_load(self) -> None:
        if self._model_path is None or not self._model_path.is_file():
            return
        try:
            import onnxruntime as ort

            self._session = ort.InferenceSession(str(self._model_path), providers=["CPUExecutionProvider"])
            log.info("Smart Turn ONNX model loaded from %s", self._model_path)
        except Exception as exc:
            log.debug("Smart Turn ONNX unavailable, using energy VAD fallback: %s", exc)
            self._session = None

    @property
    def available(self) -> bool:
        return self._session is not None

    def predict_probability(self, audio_16k: np.ndarray) -> float:
        """Return completion probability [0.0, 1.0]; defaults to 1.0 if ONNX unavailable."""
        if self._session is None or audio_16k.size == 0:
            return 1.0
        try:
            floats = audio_16k.astype(np.float32) / 32768.0
            inp_name = self._session.get_inputs()[0].name
            out = self._session.run(None, {inp_name: floats.reshape(1, -1)})
            return float(np.clip(out[0].flat[0], 0.0, 1.0))
        except Exception:
            return 1.0


class SentenceSegmenter:
    """Splits streamed or complete text into natural speakable sentences."""

    def __init__(self, *, faster_first_response: bool = True, max_clause_chars: int = 240) -> None:
        self._faster_first = faster_first_response
        self._max_clause = max(60, int(max_clause_chars))
        self._buf = ""
        self._emitted_first = False

    def feed(self, chunk: str) -> list[str]:
        self._buf += chunk or ""
        out: list[str] = []
        while True:
            split_idx = self._find_split(self._buf)
            if split_idx < 0:
                break
            piece = self._buf[:split_idx].strip()
            self._buf = self._buf[split_idx:].lstrip()
            if piece:
                out.append(piece)
                self._emitted_first = True
        return out

    def flush(self) -> list[str]:
        rem = self._buf.strip()
        self._buf = ""
        if rem:
            self._emitted_first = True
            return [rem]
        return []

    def _find_split(self, text: str) -> int:
        for idx, ch in enumerate(text):
            if ch in ".!?\n":
                prefix = text[: idx + 1]
                if ch == "." and _ABBREV_RE.search(prefix):
                    continue
                if idx + 1 >= len(text) or text[idx + 1].isspace():
                    return idx + 1
            if (
                self._faster_first
                and not self._emitted_first
                and ch in ",;—"
                and idx >= 20
                and len(text[: idx + 1].split()) >= 3
            ):
                return idx + 1
        if len(text) >= self._max_clause:
            cut = text.rfind(" ", 0, self._max_clause)
            return cut + 1 if cut > 0 else self._max_clause
        return -1


def split_sentences(text: str, *, faster_first_response: bool = True) -> list[str]:
    seg = SentenceSegmenter(faster_first_response=faster_first_response)
    parts = seg.feed(text)
    parts.extend(seg.flush())
    return parts
