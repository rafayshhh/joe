"""Groq Whisper transcription, with guards so a quiet or empty clip is not sent.

The API key is read from .env and is never written to the log. The local
recognizer (Vosk, in joe.voice.speech) is the offline fallback when this
call cannot be made.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv

from joe.core.config import Config
from joe.core.keys import GeminiKeyPool
from joe.core.parser import normalise
from joe.core.usage import UsageTracker, format_key_label
from joe.voice.gain import peak_and_rms

log = logging.getLogger(__name__)

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
KEY_ENV = "GROQ_API_KEY"

# Words that do not name a target. A short hint echo such as "karo" has none.
_FILLER = {"karo", "please", "mera", "my", "the", "of", "a", "for", "me"}
_VERBS = {
    "kholo",
    "chalao",
    "dhoondo",
    "open",
    "launch",
    "start",
    "run",
    "play",
    "search",
    "find",
}
_ARABIC_SCRIPT = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF\u0900-\u097F]"
)

_HALLUCINATION_PHRASES = frozenset({
    "thank you for watching",
    "thanks for watching",
    "thank you so much for watching",
    "please subscribe",
    "like and subscribe",
    "subscribe to my channel",
    "subtitles by",
    "amara org",
    "mbc",
    "you",
})


def is_whisper_hallucination(text: str) -> bool:
    """Return True if Whisper output matches a known silence/noise hallucination."""
    cleaned = " ".join(re.findall(r"\w+", text.casefold()))
    if not cleaned:
        return True
    if cleaned in _HALLUCINATION_PHRASES:
        return True
    return any(cleaned.startswith(prefix) for prefix in ("thank you for watching", "thanks for watching", "subtitles by"))


@dataclass(frozen=True)
class CloudResult:
    """text is None when the caller should use the local recognizer."""

    text: str | None
    reason: str


def peak_level(audio: np.ndarray) -> float:
    """Loudest sample in the clip, from 0 to 1."""
    if audio.size == 0:
        return 0.0
    return float(np.max(np.abs(audio.astype(np.int32))) / 32768.0)


def is_hint_echo(text: str, phrases: tuple[str, ...]) -> bool:
    """True when Whisper echoed the hint instead of hearing a command.

    "karo" and "open karo" are echoes. "Valorant kholo" is a command: it has
    a verb and a separate target, so it is kept even though both words are
    in the hint list. Multi-phrase echoes of the prompt list (e.g.
    "Joe, Organize my Downloads, Valorant kholo, Spotify chalao") are also
    caught and discarded.
    """
    # Command normalization strips greetings and wake phrases. Never discard
    # ordinary replies such as "yes", "hello" or "okay" on that basis.
    words = normalise(text).split()
    if not words:
        raw = " ".join(re.findall(r"\w+", text.casefold()))
        return raw in {"", "joe", "hey joe", "hello joe", "hi joe", "okay joe", "ok joe"}
    hints = {tuple(normalise(p).split()) for p in phrases}
    hints.discard(())
    vocabulary = {word for phrase in hints for word in phrase}

    # Count distinct spans, not substrings or shorter names nested in a hint.
    hits = 0
    index = 0
    while index < len(words):
        span = max((len(p) for p in hints if tuple(words[index : index + len(p)]) == p), default=0)
        if span:
            hits += 1
            if hits >= 2:
                return True
        index += max(1, span)

    if len(words) > 3:
        return False

    if any(word not in vocabulary for word in words):
        return False
    targets = [word for word in words if word not in _VERBS and word not in _FILLER]
    return not targets


class GroqTranscriber:
    """Sends one recorded clip to Groq. Never raises."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._usage_path = config.root / "logs" / "groq_stt_usage.json"
        self._usage = UsageTracker(config.root / "logs" / "joe.db")
        self._lock = threading.Lock()
        self._session = requests.Session()
        load_dotenv(config.root / ".env")

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> CloudResult:
        settings = self._config.stt
        peak, rms = peak_and_rms(audio)
        log.info("Speech clip after gain peak=%.4f rms=%.4f", peak, rms)
        if peak < settings.silence_peak:
            log.info("Clip is quieter than %.4f after gain, not sending it to Groq", settings.silence_peak)
            return CloudResult("", "silence")

        key = os.environ.get(KEY_ENV, "").strip()
        if not key:
            log.warning("%s is not set, using local speech", KEY_ENV)
            return CloudResult(None, "missing-key")

        lang_hint = (settings.language_hint or "").strip().lower() or None
        if lang_hint == "auto":
            lang_hint = None
        audio_seconds = float(audio.size) / max(1, int(sample_rate))
        t0 = time.monotonic()
        path: Path | None = None
        try:
            path = self._write_wav(audio, sample_rate)
            status, text = self._post(path, key, language=lang_hint)
        except requests.RequestException as exc:
            self._usage.record_groq_stt(
                model=settings.model,
                audio_seconds=audio_seconds,
                status="error",
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            log.warning("Groq speech failed (%s), using local speech", type(exc).__name__)
            return CloudResult(None, "network")
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

        self._usage.record_groq_stt(
            model=settings.model,
            audio_seconds=audio_seconds,
            status="ok" if status == 200 else ("429" if status == 429 else f"http-{status}"),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )

        if status == 429:
            log.warning("Groq speech rate limit hit, using local speech")
            return CloudResult(None, "rate-limit")
        if status == 401:
            log.warning("Groq rejected the API key, using local speech")
            return CloudResult(None, "rejected-key")
        if status != 200 or text is None:
            log.warning("Groq speech HTTP %s, using local speech", status)
            return CloudResult(None, f"http-{status}")

        if is_hint_echo(text, settings.prompt_phrases):
            log.info("Groq returned a hint echo, ignoring it")
            return CloudResult("", "hint-echo")

        if is_whisper_hallucination(text):
            log.info("Discarding likely noise transcript")
            return CloudResult("", "hallucination")

        if (
            settings.romanize_with_gemini
            and self._config.llm.enabled
            and self._config.llm.provider == "gemini"
            and _has_arabic_script(text)
        ):
            roman = _romanize(text, self._config.llm.model, root=self._config.root)
            if roman:
                text = roman

        _note_transcript(text, settings.log_transcripts)
        return CloudResult(text, "groq")

    def _post(self, path: Path, key: str, language: str | None = None) -> tuple[int, str | None]:
        settings = self._config.stt
        self._count_request()
        fields = {
            "model": settings.model,
            "response_format": "json",
            "temperature": str(settings.temperature),
            "prompt": settings.prompt,
        }
        if language:
            fields["language"] = language
        with path.open("rb") as handle:
            response = self._session.post(
                URL,
                headers={"Authorization": f"Bearer {key}"},
                files={"file": ("speech.wav", handle, "audio/wav")},
                data=fields,
                timeout=(5, 15),
            )
        if response.status_code != 200:
            return response.status_code, None
        try:
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
                return response.status_code, None
            text = payload["text"].strip()
        except ValueError:
            return response.status_code, None
        return response.status_code, text

    def _count_request(self) -> None:
        today = date.today().isoformat()
        with self._lock:
            data: dict = {}
            try:
                if self._usage_path.exists():
                    data = json.loads(self._usage_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = {}
            if data.get("date") != today:
                data = {"date": today, "count": 0}
            count = int(data.get("count", 0)) + 1
            data["count"] = count
            try:
                self._usage_path.parent.mkdir(parents=True, exist_ok=True)
                self._usage_path.write_text(json.dumps(data), encoding="utf-8")
            except OSError:
                log.warning("Could not record the Groq request count")
                return
        limit = self._config.stt.daily_warn_at
        if count >= limit:
            log.warning("Groq speech requests today: %d (warning at %d)", count, limit)

    @staticmethod
    def _write_wav(audio: np.ndarray, sample_rate: int) -> Path:
        fd, name = tempfile.mkstemp(suffix=".wav", prefix="joe_groq_")
        os.close(fd)
        path = Path(name)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(audio.astype(np.int16).tobytes())
        return path


def _has_arabic_script(text: str) -> bool:
    return bool(_ARABIC_SCRIPT.search(text or ""))


_romanize_pool: GeminiKeyPool | None = None
_romanize_clients: dict[str, object] = {}
_romanize_lock = threading.Lock()


def _get_romanize_pool(root: Path | None) -> GeminiKeyPool:
    """Return a process-wide GeminiKeyPool for romanization (created once)."""
    global _romanize_pool
    with _romanize_lock:
        if _romanize_pool is None:
            _romanize_pool = GeminiKeyPool(root)
        else:
            _romanize_pool.refresh()
        return _romanize_pool


def _get_romanize_client(api_key: str):
    """Return a cached genai.Client for the given key (one client per key)."""
    with _romanize_lock:
        cached = _romanize_clients.get(api_key)
        if cached is not None:
            return cached
    from google import genai

    client = genai.Client(api_key=api_key)
    with _romanize_lock:
        _romanize_clients[api_key] = client
    return client


def _romanize(text: str, model: str, root: Path | None = None) -> str | None:
    """Ask Gemini for Hinglish spelling. Returns None when that is not possible."""
    try:
        from google.genai import types
    except ImportError:
        return None

    pool = _get_romanize_pool(root)
    candidates = pool.candidates(model)
    if not candidates:
        log.info("Transcript still has Arabic script and no Gemini API key is set")
        return None

    for key_num, gemini_key in candidates:
        t0 = time.monotonic()
        try:
            client = _get_romanize_client(gemini_key)
            response = client.models.generate_content(
                model=model,
                contents=(
                    "Rewrite the following in Roman Urdu (Hinglish spelling). "
                    "Keep English words unchanged. Return only the rewritten text.\n"
                    f"{text}"
                ),
                config=types.GenerateContentConfig(
                    temperature=0,
                    http_options=types.HttpOptions(timeout=15000),
                ),
            )
            rewritten = (response.text or "").strip()
            pool.mark_success(key_num, model)
            if root is not None:
                UsageTracker(root / "logs" / "joe.db").record_gemini(
                    feature="romanize",
                    action="hinglish",
                    model=model,
                    key_label=format_key_label(key_num, gemini_key),
                    status="ok",
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    response=response,
                )
            if rewritten:
                return rewritten
        except Exception as exc:
            reason = pool.mark_failure(key_num, exc, model)
            if root is not None:
                UsageTracker(root / "logs" / "joe.db").record_gemini(
                    feature="romanize",
                    action="hinglish",
                    model=model,
                    key_label=format_key_label(key_num, gemini_key),
                    status=reason,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
    return None


def _note_transcript(text: str, enabled: bool) -> None:
    if enabled:
        log.info("pipeline transcript: %r", text)
    else:
        log.info("pipeline transcript hidden (%d words)", len(text.split()))
