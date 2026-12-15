"""Proactive FocusGuard (doomscroll nudges) for Joe."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import time

DEFAULT_DISTRACTION_KEYWORDS: tuple[str, ...] = (
    "youtube shorts",
    "tiktok",
    "instagram",
    "reels",
    "x.com",
    "twitter",
    "reddit",
)


def active_window_title() -> str:
    """Return the foreground window title on Windows, or empty string."""
    if os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


class FocusGuard:
    """Detects prolonged distraction browsing via window titles (no screenshots)."""

    def __init__(
        self,
        *,
        trigger_seconds: float = 420.0,
        snooze_seconds: float = 300.0,
        max_snoozes: int = 2,
    ) -> None:
        self._trigger_seconds = max(10.0, float(trigger_seconds))
        self._snooze_seconds = max(10.0, float(snooze_seconds))
        self._max_snoozes = max(0, int(max_snoozes))
        self._started_at: float | None = None
        self._away_since: float | None = None
        self._snooze_until: float = 0.0
        self._snoozes_used: int = 0
        self._last_site: str = ""

    def matched_distraction(self, title: str) -> str:
        low = (title or "").lower()
        for kw in DEFAULT_DISTRACTION_KEYWORDS:
            if kw in low:
                return kw
        return ""

    def poll(self, title: str | None = None, *, now: float | None = None) -> str | None:
        """Return a gentle Joe nudge when distraction exceeds threshold, else None."""
        t = time.monotonic() if now is None else float(now)
        current_title = active_window_title() if title is None else title
        hit = self.matched_distraction(current_title)
        if not hit:
            self._started_at = None
            self._last_site = ""
            if self._away_since is None:
                self._away_since = t
            elif t - self._away_since >= 60.0:
                self._snoozes_used = 0
            return None

        self._away_since = None
        if t < self._snooze_until:
            return None

        if self._started_at is None or hit != self._last_site:
            self._started_at = t
            self._last_site = hit
            return None

        if t - self._started_at >= self._trigger_seconds:
            self._started_at = t
            return f"You've been scrolling {hit} for a while... everything okay, or are we avoiding something?"
        return None

    def snooze(self, *, now: float | None = None) -> bool:
        if self._snoozes_used >= self._max_snoozes:
            return False
        t = time.monotonic() if now is None else float(now)
        self._snoozes_used += 1
        self._snooze_until = t + self._snooze_seconds
        return True
