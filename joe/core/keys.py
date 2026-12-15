"""Thread-safe Gemini API key pool with per-(key, model) cooldowns and failover."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

log = logging.getLogger(__name__)

GEMINI_KEY_ENVS: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "GEMINI_API_KEY_1",
    "GEMINI_API_KEY_2",
    "GEMINI_API_KEY_3",
)


def mask_key(key: str) -> str:
    """Return a log-safe suffix for an API key without exposing the secret."""
    clean = (key or "").strip()
    if len(clean) <= 4:
        return "****"
    return f"...{clean[-4:]}"


def load_gemini_keys(root: Path | None = None) -> list[str]:
    """Load deduplicated Gemini API keys in priority order from env / .env."""
    if root is not None:
        load_dotenv(root / ".env")

    keys: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        val = raw.strip()
        if val and val not in seen:
            seen.add(val)
            keys.append(val)

    multi = os.environ.get("GEMINI_API_KEYS", "")
    if multi:
        for item in multi.split(","):
            _add(item)

    for env_name in GEMINI_KEY_ENVS:
        _add(os.environ.get(env_name, ""))

    return keys


def classify_gemini_error(exc: Exception) -> tuple[str, float, bool]:
    """Return (short_reason, cooldown_seconds, key_wide) for a Gemini exception."""
    if isinstance(exc, TimeoutError):
        return "timeout", 20.0, False
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    text = str(exc).lower()
    if code == 429 or "429" in text or "resource_exhausted" in text or "quota" in text:
        return "429", 90.0, False
    if code in {401, 403} or "api key not valid" in text or "api_key_invalid" in text or "permission_denied" in text:
        return "invalid-key", 3600.0, True
    if isinstance(exc, (ConnectionError, OSError)) or "getaddrinfo" in text or "connection" in text:
        return "no internet", 15.0, True
    if code == 400:
        return "400", 30.0, False
    if code == 404 or "not_found" in text or "no longer available" in text:
        return "404", 3600.0, False
    if code is not None:
        try:
            if int(code) >= 500:
                return str(code), 30.0, False
        except (TypeError, ValueError):
            pass
    return type(exc).__name__, 20.0, False


class GeminiKeyPool:
    """Manages multiple Gemini API keys with automatic rotation and cooldowns."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root
        self._lock = threading.Lock()
        self._keys: list[str] = []
        self._active_idx = 0
        self._cooldowns: dict[tuple[int, str], float] = {}
        self.refresh()

    def refresh(self) -> list[str]:
        """Reload keys from environment/.env while keeping valid cooldowns."""
        loaded = load_gemini_keys(self._root)
        with self._lock:
            if loaded != self._keys:
                self._keys = loaded
                self._active_idx = 0
                self._cooldowns.clear()
            return list(self._keys)

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._keys)

    def candidates(self, model: str = "*") -> list[tuple[int, str]]:
        """Return healthy (1-based index, key) pairs starting from active key."""
        self.refresh()
        now = time.monotonic()
        with self._lock:
            n = len(self._keys)
            if n == 0:
                return []
            healthy: list[tuple[int, str]] = []
            for offset in range(n):
                idx = (self._active_idx + offset) % n
                key_until = self._cooldowns.get((idx, "*"), 0.0)
                model_until = self._cooldowns.get((idx, model), 0.0)
                if now >= key_until and now >= model_until:
                    healthy.append((idx + 1, self._keys[idx]))
            return healthy

    def mark_success(self, key_num: int, model: str = "*") -> None:
        idx = key_num - 1
        with self._lock:
            if 0 <= idx < len(self._keys):
                self._active_idx = idx
                self._cooldowns.pop((idx, "*"), None)
                self._cooldowns.pop((idx, model), None)

    def mark_failure(self, key_num: int, exc: Exception, model: str = "*") -> str:
        reason, cooldown_s, key_wide = classify_gemini_error(exc)
        idx = key_num - 1
        until = time.monotonic() + cooldown_s
        with self._lock:
            if 0 <= idx < len(self._keys):
                scope = "*" if key_wide else model
                self._cooldowns[(idx, scope)] = until
                if self._keys:
                    self._active_idx = (idx + 1) % len(self._keys)
                masked = mask_key(self._keys[idx])
                log.warning(
                    "Gemini key#%d (%s) failed on %s (%s); cooling down %.0fs",
                    key_num,
                    masked,
                    model,
                    reason,
                    cooldown_s,
                )
        return reason
