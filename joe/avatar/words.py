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
    "r": 13,
    "l": 14,
    "sz": 15,
    "j": 16,
    "tdn": 19,
    "kg": 20,
    "بمپबमप": 21,
    "فफ": 18,
    "وओऊउ": 8,
    "اआअ": 1,
    "یईइ": 6,
}
CODES = {letter: code for letters, code in GROUPS.items() for letter in letters}


_PAIRS = {
    "igh": 11,
    "ph": 18,
    "sh": 16,
    "ch": 16,
    "th": 17,
    "ng": 20,
    "ee": 6,
    "ea": 6,
    "oo": 7,
    "ou": 9,
    "oi": 10,
    "oy": 10,
}
_PARTS = re.compile("|".join(_PAIRS) + r"|[^\W_]")


def _shapes(word):
    parts = _PARTS.findall(word.casefold())
    if len(parts) > 3 and parts[-1] == "e" and parts[-2] not in ("e", "l"):
        parts.pop()
        if parts[-2] == "i":
            parts[-2] = "igh"
    codes = []
    for part in parts:
        code = _PAIRS.get(part, CODES.get(part, 12))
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
        weights = [1.6 if code in (1, 6, 7, 8, 9, 10, 11) else 1 for code in codes]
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
