"""Provider-independent playback timeline. All offsets are media milliseconds."""

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

REST = (0.0, 0.0, 0.0, 0.0)


def target(code):
    if code in (0, 21):
        return REST
    if code == 18:
        return (0.12, 0.0, 0.25, 1.0)
    if code in (7, 8, 10, 16, 17):
        return (0.65 if code == 8 else 0.43, 1.0, 0.0, 0.0)
    if code in (1, 2, 3, 9, 11):
        return (0.86, 0.22 if code == 3 else 0.0, 0.1, 0.0)
    if code in (4, 6):
        return (0.4, 0.0, 1.0, 0.0)
    return (0.23, 0.0, 0.35, 0.0)


@dataclass
class Timeline:
    source: Path
    duration: int
    generation: int
    cues: tuple = ()
    expressions: tuple = ()
    state: str = "buffering"
    cancelled: bool = False
    position: int = 0
    estimated: bool = False

    def __post_init__(self):
        if self.duration < 0 or any(
            t < 0 or t > self.duration or not 0 <= code <= 21 for t, code in self.cues
        ):
            raise ValueError("Invalid speech event")
        self.codes = dict(self.cues)
        self.times = sorted(self.codes)

    def cancel(self):
        self.cancelled = True
        self.state = "cancelled"

    def sample(self, generation, ms, state):
        if generation != self.generation or self.cancelled:
            return REST
        self.state = state
        if state in ("ended", "failed", "stopped"):
            return REST
        if state == "playing":
            self.position = max(0, ms)
        return self.at(self.position) if self.position else REST

    def at(self, ms):
        if self.cancelled or ms >= self.duration:
            return REST
        i = bisect_right(self.times, ms) - 1
        if i < 0:
            return REST
        start = self.times[i]
        end = self.times[i + 1] if i + 1 < len(self.times) else self.duration
        code = self.codes[start]
        if code == 0:
            return REST
        following = self.codes.get(end, 0)
        # Ease in after a true pause, never before the recorded onset. Keep
        # bilabial and dental contact cues intact even for very fast speech.
        onset = 1.0
        if code not in (18, 21) and (i == 0 or self.codes[self.times[i - 1]] == 0):
            phase = min(1.0, (ms - start) / min(45.0, (end - start) * 0.35))
            onset = phase * phase * (3 - 2 * phase)
        # Seal /p b m/ at onset and hold most of the interval. Rounding leads jaw.
        span = min(80, (end - start) * (0.30 if code in (0, 21) else 0.60))

        def blend(a, b, lead):
            f = max(0.0, min(1.0, 1 - (end - ms) / (span * lead)))
            return onset * (a + (b - a) * f * f * (3 - 2 * f))

        return tuple(
            blend(a, b, 1.25 if n == 1 else 1)
            for n, (a, b) in enumerate(
                zip(target(code), target(following), strict=True)
            )
        )


class Samples(list):
    """Keep existing level/shape consumers compatible with timestamped sources."""

    def __init__(self, timeline, fps):
        self.timeline = timeline
        super().__init__()
        for i in range(int(timeline.duration * fps / 1000) + 1):
            jaw, rounded, spread, _ = timeline.at(i * 1000 / fps)
            shape = (
                "closed"
                if jaw < 0.05
                else "o"
                if rounded > 0.5
                else "wide"
                if jaw > 0.55 or spread > 0.6
                else "small"
            )
            self.append((jaw, shape))
