"""Approximate lip targets within provider word boundaries, in media time."""

import re
from pathlib import Path

from .speech import Samples, Timeline

# Spelling hints only. No acoustic phoneme timing is inferred.
GROUPS = {
    "bmp": 21,
    "fv": 18,
    "ouw": 8,
    "eiy": 6,
    "a": 1,
    "بمپबमप": 21,
    "فफ": 18,
    "وओऊउ": 8,
    "اआअ": 1,
    "یईइ": 6,
}
CODES = {letter: code for letters, code in GROUPS.items() for letter in letters}


def _shapes(word):
    parts = re.findall(r"ph|oo|ee|ou|[a-z]|[^\W_]", word.casefold())
    if len(parts) > 3 and parts[-1] == "e" and parts[-2] not in ("e", "l"):
        parts.pop()
    codes = []
    for part in parts:
        code = 18 if part == "ph" else CODES.get(part[0], 12)
        if not codes or code != codes[-1]:
            codes.append(code)
    return codes or [1]


def word_samples(boundaries, fps):
    """Use a new playback timeline per source, including on cache hits."""
    events = {}
    previous_end = 0
    for offset, duration, word in boundaries:
        start = round(offset * 1000)
        end = round((offset + duration) * 1000)
        if start < 0 or end <= start or end > 3_600_000 or start < previous_end - 100:
            continue
        if start < previous_end:
            for t in tuple(reversed(events)):
                if t < start:
                    break
                del events[t]
        codes = _shapes(word)
        weights = [1.6 if code in (1, 6, 8) else 1 for code in codes]
        scale = (end - start) / sum(weights)
        elapsed = 0
        for code, weight in zip(codes, weights, strict=True):
            events[start + round(elapsed * scale)] = code
            elapsed += weight
        events[end] = 0
        previous_end = end
    if not events:
        return []
    return Samples(
        Timeline(Path(), previous_end + 100, -1, tuple(events.items()), estimated=True),
        fps,
    )
