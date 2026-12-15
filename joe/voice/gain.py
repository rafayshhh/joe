"""Automatic gain for quiet speech, with a gate so room noise stays quiet."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from joe.core.config import AudioSettings


def peak_and_rms(audio: np.ndarray) -> tuple[float, float]:
    """Peak and RMS on a 0-to-1 scale."""
    if audio.size == 0:
        return 0.0, 0.0
    samples = np.abs(audio.astype(np.float32) / 32768.0)
    return float(np.max(samples)), float(np.sqrt(np.mean(np.square(samples))))


@dataclass
class GainStats:
    peak_before: float
    rms_before: float
    peak_after: float
    rms_after: float
    gain: float
    noise_floor: float


def apply_gain(audio: np.ndarray, noise_floor: float, settings: AudioSettings) -> tuple[np.ndarray, GainStats]:
    """Amplify a clip toward target_peak, unless it is only background noise."""
    peak_before, rms_before = peak_and_rms(audio)
    gate = max(0.0, noise_floor) * settings.gate_ratio
    if rms_before <= gate or peak_before <= 1e-6:
        return audio, GainStats(peak_before, rms_before, peak_before, rms_before, 1.0, noise_floor)

    needed = settings.target_peak / peak_before
    gain = min(settings.max_gain, max(1.0, needed))
    boosted = np.clip(audio.astype(np.float32) * gain, -32768, 32767).astype(np.int16)
    peak_after, rms_after = peak_and_rms(boosted)
    return boosted, GainStats(peak_before, rms_before, peak_after, rms_after, gain, noise_floor)


class ActivityGate:
    """Detect changes above local room energy before applying capture gain."""

    warmup_frames = 5

    def __init__(self, settings: AudioSettings) -> None:
        self.minimum = settings.vad_threshold() / max(1.0, settings.max_gain)
        self.ratio = max(1.25, settings.gate_ratio)
        self.threshold = self.minimum
        self.noise_floor = 0.0
        self._levels: deque[float] = deque(maxlen=24)
        self._recent: deque[float] = deque(maxlen=3)

    def update(self, rms: float, started: bool) -> bool:
        # Use the quieter fifth of recent frames. Once speech starts, do not
        # let sustained vowels raise the noise floor and cut the speaker off.
        if not started or rms <= self.noise_floor * self.ratio:
            self._levels.append(rms)
            ordered = sorted(self._levels)
            self.noise_floor = ordered[(len(ordered) - 1) // 5]
        ratio = 1 + 0.65 * (self.ratio - 1) if started else self.ratio
        self.threshold = max(self.minimum, self.noise_floor * ratio)
        self._recent.append(rms)
        if started:
            return rms > self.threshold
        # Reject isolated impacts. Audio from the warmup stays in pre-roll.
        return len(self._levels) >= self.warmup_frames and sum(
            level > self.threshold for level in self._recent
        ) >= 2


class StreamingGain:
    """Per-frame gain for the wake-word stream. The noise floor follows quiet frames."""

    def __init__(self, settings: AudioSettings) -> None:
        self._settings = settings
        self.noise_floor: float | None = None

    def apply(self, frame: np.ndarray) -> tuple[np.ndarray, GainStats]:
        _peak, rms = peak_and_rms(frame)
        if self.noise_floor is None:
            self.noise_floor = rms
        elif rms < self.noise_floor:
            # Track downward quickly so a loud initial frame doesn't lock out quiet speech.
            self.noise_floor = 0.5 * self.noise_floor + 0.5 * rms
        elif rms <= self.noise_floor * self._settings.gate_ratio:
            self.noise_floor = 0.9 * self.noise_floor + 0.1 * rms
        return apply_gain(frame, self.noise_floor, self._settings)
