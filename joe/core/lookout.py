"""Background Lookout screen-diff watcher for Joe."""

from __future__ import annotations

import threading

import numpy as np


def frame_diff_ratio(prev: np.ndarray | None, curr: np.ndarray) -> float:
    """Return normalized mean absolute pixel difference (0.0-1.0) between two uint8 frames."""
    if prev is None or prev.shape != curr.shape or curr.size == 0:
        return 1.0
    diff = np.abs(curr.astype(np.int16) - prev.astype(np.int16))
    return float(np.mean(diff) / 255.0)


class LookoutWatcher:
    """Tracks a user-requested visual condition and deduplicates unchanged frames."""

    def __init__(self, change_threshold: float = 0.05) -> None:
        self._threshold = max(0.005, float(change_threshold))
        self._lock = threading.Lock()
        self._condition: str = ""
        self._last_thumb: np.ndarray | None = None

    @property
    def active(self) -> bool:
        with self._lock:
            return bool(self._condition)

    @property
    def condition(self) -> str:
        with self._lock:
            return self._condition

    def start(self, condition: str) -> None:
        with self._lock:
            self._condition = (condition or "").strip()
            self._last_thumb = None

    def stop(self) -> None:
        with self._lock:
            self._condition = ""
            self._last_thumb = None

    def should_inspect(self, thumb: np.ndarray) -> bool:
        """Return True when active and frame changed beyond threshold."""
        with self._lock:
            if not self._condition:
                return False
            ratio = frame_diff_ratio(self._last_thumb, thumb)
            if ratio >= self._threshold:
                self._last_thumb = thumb.copy()
                return True
            return False
