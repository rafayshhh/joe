"""Expressive voice output (TTS) for Joe.

Synthesis runs on a background worker thread; playback runs on the Qt UI
thread via QMediaPlayer so `started` and `finished` signals always coordinate
cleanly with microphone echo-gating.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import wave
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path

import numpy as np
from PyQt6.QtCore import (
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    QUrl,
    pyqtSignal,
    pyqtSlot,
)
from PyQt6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

from joe.audio.local_voice import synthesize
from joe.avatar.speech import REST, Timeline
from joe.avatar.words import word_samples
from joe.core.config import Config
from joe.core.keys import GeminiKeyPool
from joe.core.usage import UsageTracker, format_key_label
from joe.voice.smart_turn import split_sentences

log = logging.getLogger(__name__)



EMOTION_CUES: dict[str, str] = {
    "lonely_fix": "Speak softly, tenderly, intimately, with quiet concern and warmth",
    "empathetic": "Speak gently, calmly, with deep empathy and unhurried reassurance",
    "quiet_comfort": "Speak very softly and slowly, like sitting close in a quiet room",
    "guarded_deflection": "Speak with gentle knowing warmth and a soft, perceptive half-smile",
    "playful_tease": "Speak lightly, affectionately, with subtle wit and a warm smile",
    "proud_warmth": "Speak warmly and brightly, genuinely proud and affectionate",
    "warm": "Speak warmly, softly, and naturally, like a close companion",
    "attentive": "Speak softly and curiously, listening closely",
    "playful": "Speak lightly, affectionately, with a gentle smile in your voice",
    "reflective": "Speak quietly, thoughtfully, with soft poetic calm",
}

EDGE_PROSODY: dict[str, tuple[str, str]] = {
    "lonely_fix": ("+4%", "-2Hz"),
    "empathetic": ("+6%", "-1Hz"),
    "quiet_comfort": ("+4%", "-2Hz"),
    "guarded_deflection": ("+8%", "+0Hz"),
    "playful_tease": ("+12%", "+2Hz"),
    "proud_warmth": ("+11%", "+2Hz"),
    "warm": ("+10%", "+0Hz"),
    "attentive": ("+10%", "+1Hz"),
    "playful": ("+12%", "+2Hz"),
    "reflective": ("+6%", "-1Hz"),
}

_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_BARE_URL = re.compile(r"https?://\S+")
_MARKDOWN_PREFIX = re.compile(r"^\s{0,3}(?:#{1,6}\s+|>+\s+|[-*+]\s+|\d+\.\s+)", re.MULTILINE)
_STAGE_ASTERISK = re.compile(
    r"(?<!\*)\*(?:smiles?|laughs?|sighs?|chuckles?|giggles?|nods?|winks?|grins?|shrugs?|blushes?|whispers?|pauses?|softly|teases?|clears throat|looks away|leans in)[^*\n]{0,40}\*(?!\*)",
    re.IGNORECASE,
)
_STAGE_PARENS = re.compile(r"\([^()\n]{1,60}\)")
_STAGE_BRACKETS = re.compile(r"\[[^\[\]\n]{1,60}\]")
_MARKDOWN_EMPHASIS = re.compile(r"[*_`~]+")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "]+",
    flags=re.UNICODE,
)


def edge_rate_for_speed(speed: float, emotion: str = "warm") -> str:
    """Return an edge-tts rate string (e.g. '+10%') derived from tts.speed."""
    clamped = max(0.75, min(1.75, float(speed or 1.15)))
    # 1.15 -> +10%, 1.00 -> +0%, 1.30 -> +20%
    base_pct = round((clamped - 1.0) * (10.0 / 0.15))
    emo_delta = {
        "playful_tease": 2,
        "playful": 2,
        "proud_warmth": 1,
        "reflective": -2,
        "quiet_comfort": -2,
    }.get(emotion, 0)
    total = max(-30, min(60, base_pct + emo_delta))
    return f"{total:+d}%"


def clean_for_speech(text: str) -> str:
    """Strip markdown, URLs, emojis, and stage directions so TTS speaks cleanly."""
    cleaned = _MARKDOWN_LINK.sub(r"\1", text or "")
    cleaned = _BARE_URL.sub("", cleaned)
    cleaned = _MARKDOWN_PREFIX.sub("", cleaned)
    cleaned = _STAGE_ASTERISK.sub(" ", cleaned)
    cleaned = _STAGE_PARENS.sub(" ", cleaned)
    cleaned = _STAGE_BRACKETS.sub(" ", cleaned)
    cleaned = _EMOJI_RE.sub("", cleaned)
    stripped = _MARKDOWN_EMPHASIS.sub("", cleaned)
    return " ".join(stripped.split()).strip()


class _SynthJob(QRunnable):
    def __init__(self, fn) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        self._fn()


class VoiceResponder(QObject):
    """Speaks Joe's replies aloud using neural TTS with offline SAPI fallback."""

    started = pyqtSignal()
    finished = pyqtSignal()
    failed = pyqtSignal(str)
    speech_level_changed = pyqtSignal(float)
    articulation = pyqtSignal(object)
    speech_frame_changed = pyqtSignal(float, str)  # normalized_level, mouth_shape
    playback_progress = pyqtSignal(int, int)  # position_ms, duration_ms

    _stream_done = pyqtSignal(int)
    _worker_ready = pyqtSignal(str, object, object, int)  # path, envelope_list, cancel_token, generation
    _worker_chunk_ready = pyqtSignal(str, object, object, int)  # streamed chunk path, envelope_list, cancel_token, gen
    _worker_prefetch_ready = pyqtSignal(str, object, object, int, str)  # path, env, token, gen, text
    _worker_failed = pyqtSignal(str, object, int)

    def __init__(self, config: Config, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._key_pool = GeminiKeyPool(config.root)
        self._usage = UsageTracker(config.root / "logs" / "joe.db")
        self._clients: dict[str, object] = {}
        self._client_lock = threading.Lock()
        self._audio_cache: OrderedDict[tuple[str, ...], bytes] = OrderedDict()
        self._edge_cache: OrderedDict[tuple[str, ...], tuple[bytes, list[tuple[float, str]]]] = OrderedDict()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._prefetch_pool = QThreadPool(self)
        self._prefetch_pool.setMaxThreadCount(1)
        self._cancel_lock = threading.Lock()
        self._active_cancel: threading.Event | None = None
        self._speech_generation: int = 0
        self._shutting_down = False
        self._muted = not config.tts.enabled
        self._current_file: Path | None = None
        self._current_text: str = ""
        self._sentence_queue: list[tuple[str, str]] = []
        self._prefetched_queue: list[tuple[Path, list[tuple[float, str]], str]] = []
        self._prefetch_in_flight: bool = False
        self._chunk_queue: list[tuple[Path, list[tuple[float, str]]]] = []
        self._envelope: list[tuple[float, str]] = []
        self._env_fps = 75

        self._stream_open = False
        self.timeline = None
        self._devices = QMediaDevices(self)
        self._devices.audioOutputsChanged.connect(self._refresh_device)
        self._output = QAudioOutput(self)
        self._output.setVolume(max(0.0, min(1.0, config.sounds.volume)))
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._output)
        self._player.mediaStatusChanged.connect(self._on_media_status)
        self._player.errorOccurred.connect(self._on_media_error)

        self._level_timer = QTimer(self)
        self._level_timer.setInterval(14)  # ~71 Hz sampling of 75 Hz envelope
        self._level_timer.timeout.connect(self._emit_speech_level)

        self._stream_done.connect(self._on_stream_done)
        self._worker_ready.connect(self._play_file)
        self._worker_chunk_ready.connect(self._on_worker_chunk_ready)
        self._worker_prefetch_ready.connect(self._on_prefetch_ready)
        self._worker_failed.connect(self._on_synth_failed)

    @property
    def enabled(self) -> bool:
        return self._config.tts.enabled and not self._muted

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        self._output.setMuted(muted)
        if muted:
            self.stop()

    def speak(self, text: str, emotion: str = "warm") -> bool:
        """Synthesize and play `text`. Returns False if TTS is off or empty."""
        cleaned = clean_for_speech(text)
        if not cleaned or not self.enabled or self._shutting_down:
            return False

        self.stop()
        sentences = split_sentences(cleaned, faster_first_response=True)
        first = sentences[0] if sentences else cleaned
        self._sentence_queue = [(s, emotion) for s in sentences[1:]]
        return self._enqueue_utterance(first, emotion)

    def _enqueue_utterance(self, text: str, emotion: str) -> bool:
        token = threading.Event()
        with self._cancel_lock:
            self._speech_generation += 1
            gen = self._speech_generation
            self._active_cancel = token
        self._stream_open = self._config.tts.provider == "gemini"
        self._current_text = text
        self._pool.start(_SynthJob(lambda: self._synthesize(text, emotion, token, gen)))
        return True

    def after_tail(self, delay_ms, callback):
        generation = self._speech_generation
        QTimer.singleShot(delay_ms, lambda: callback() if self._speech_generation == generation else None)

    def may_echo_stop(self) -> bool:
        """Suppress acoustic stop when the synthesizer itself says that word."""
        if self.timeline is None or self.timeline.position <= 0:
            return False
        return bool(re.search(r"\bstop\b", self._current_text, re.IGNORECASE))

    def estimated_heard_text(self) -> str:
        """Estimate the portion of the current utterance actually heard before interruption."""
        text = self._current_text.strip()
        if not text:
            return ""
        dur = int(self._player.duration() or 0)
        pos = int(self._player.position() or 0)
        if dur <= 0 or pos <= 0:
            return ""
        frac = max(0.05, min(1.0, pos / float(dur)))
        words = text.split()
        keep = max(1, round(len(words) * frac))
        return " ".join(words[:keep])

    def stop(self) -> None:
        with self._cancel_lock:
            self._speech_generation += 1
            if self._active_cancel is not None:
                self._active_cancel.set()
        self._stream_open = False
        self._sentence_queue.clear()
        self._prefetch_in_flight = False
        for pre_path, _, _ in self._prefetched_queue:
            try:
                pre_path.unlink(missing_ok=True)
            except OSError:
                pass
        self._prefetched_queue.clear()
        for chunk_path, _ in self._chunk_queue:
            try:
                chunk_path.unlink(missing_ok=True)
            except OSError:
                pass
        self._chunk_queue.clear()
        self._player.stop()
        self._cleanup_file()

    def shutdown(self, timeout_ms: int = 2000) -> None:
        self._shutting_down = True
        self.stop()
        self._pool.waitForDone(timeout_ms)
        self._prefetch_pool.waitForDone(timeout_ms)
        self._retry_pending_unlinks()

    # Worker synthesis

    def _emit_safe(self, signal, *args) -> bool:
        if self._shutting_down:
            return False
        try:
            signal.emit(*args)
            return True
        except RuntimeError:
            return False

    def _synthesize(self, text: str, emotion: str, token: threading.Event, gen: int = 0) -> None:
        if token.is_set() or self._shutting_down:
            return

        path: Path | None = None
        edge_envelope: list[tuple[float, str]] = []
        gemini_streamed = False
        try:
            provider = self._config.tts.provider
            if provider == "edge":
                path, edge_envelope = self._synth_edge_with_envelope(text, emotion)
            elif provider == "gemini":
                gemini_streamed = self._synth_gemini_stream(text, emotion, token, gen)

            if not gemini_streamed and path is None and not token.is_set():
                path, edge_envelope = synthesize(text, gen, self._env_fps)
        except Exception as exc:
            log.warning("Unexpected TTS synthesis error: %s", type(exc).__name__)
            if path is not None:
                path.unlink(missing_ok=True)
            path = None

        if token.is_set() or self._shutting_down:
            if path is not None:
                path.unlink(missing_ok=True)
            return

        if gemini_streamed:
            self._emit_safe(self._stream_done, gen)
            return

        if path is None:
            self._emit_safe(self._worker_failed, "Voice synthesis unavailable", token, gen)
            return

        envelope = (
            edge_envelope
            if edge_envelope
            else (_compute_wav_envelope(path, fps=self._env_fps) if path.suffix.lower() == ".wav" else [])
        )
        if not self._emit_safe(self._worker_ready, str(path), envelope, token, gen):
            path.unlink(missing_ok=True)
        elif self._config.tts.provider == "gemini":
            self._emit_safe(self._stream_done, gen)

    def _client_for_key(self, api_key: str):
        with self._client_lock:
            cached = self._clients.get(api_key)
            if cached is not None:
                return cached
        from google import genai

        client = genai.Client(api_key=api_key)
        with self._client_lock:
            self._clients[api_key] = client
        return client

    def _gemini_cache_key(self, text: str, emotion: str) -> tuple[str, ...]:
        tts = self._config.tts
        return (tts.model, tts.voice_name, str(tts.speed), emotion, text)

    def _edge_cache_key(self, text: str, emotion: str) -> tuple[str, ...]:
        tts = self._config.tts
        return (tts.edge_voice, str(tts.speed), emotion, text)

    def _synth_gemini_stream(self, text: str, emotion: str, token: threading.Event, gen: int) -> bool:
        """Stream Gemini TTS PCM chunks and emit playback as soon as the first chunk arrives."""
        cache_key = self._gemini_cache_key(text, emotion)
        with self._client_lock:
            cached_pcm = self._audio_cache.get(cache_key)
            if cached_pcm is not None:
                self._audio_cache.move_to_end(cache_key)
                path = _write_pcm_wav(cached_pcm, sample_rate=24000)
                env = _compute_pcm_envelope(cached_pcm, sample_rate=24000, fps=self._env_fps)
                if not self._emit_safe(self._worker_ready, str(path), env, token, gen):
                    path.unlink(missing_ok=True)
                return True

        try:
            from google.genai import types
        except ImportError:
            return False

        cue = EMOTION_CUES.get(emotion, EMOTION_CUES["warm"])
        speed = float(getattr(self._config.tts, "speed", 1.15) or 1.15)
        pace_hint = (
            f"Speak at a natural, brisk, conversational pace ({speed:.2f}x) with no long pauses."
            if speed >= 1.05
            else "Speak at a natural conversational pace."
        )
        prompt = f"{cue}. {pace_hint}: {text}"
        tts_models: list[str] = []
        for m in (self._config.tts.model, "gemini-2.5-flash-preview-tts"):
            if m and m not in tts_models:
                tts_models.append(m)

        for model_name in tts_models:
            candidates = self._key_pool.candidates(model_name)
            if not candidates:
                continue
            for key_num, api_key in candidates:
                t0 = time.monotonic()
                emitted_first = False
                try:
                    client = self._client_for_key(api_key)
                    stream = client.models.generate_content_stream(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_modalities=["AUDIO"],
                            speech_config=types.SpeechConfig(
                                voice_config=types.VoiceConfig(
                                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                        voice_name=self._config.tts.voice_name
                                    )
                                )
                            ),
                            http_options=types.HttpOptions(
                                timeout=max(10_000, int(self._config.tts.timeout_s * 1000))
                            ),
                        ),
                    )
                    full_pcm = bytearray()
                    pending_pcm = bytearray()
                    last_chunk = None
                    min_first_bytes = 24000 * 2 // 4  # ~250ms of 24kHz 16-bit mono PCM
                    for chunk in stream:
                        last_chunk = chunk
                        if token.is_set() or self._shutting_down:
                            return True
                        cands = getattr(chunk, "candidates", None) or []
                        for cand in cands:
                            content = getattr(cand, "content", None)
                            parts = getattr(content, "parts", None) or []
                            for p in parts:
                                inline = getattr(p, "inline_data", None)
                                data = getattr(inline, "data", None) if inline is not None else None
                                if data:
                                    full_pcm.extend(data)
                                    pending_pcm.extend(data)
                        if not emitted_first and len(pending_pcm) >= min_first_bytes:
                            pcm_bytes = bytes(pending_pcm)
                            pending_pcm.clear()
                            c_path = _write_pcm_wav(pcm_bytes, sample_rate=24000)
                            c_env = _compute_pcm_envelope(pcm_bytes, sample_rate=24000, fps=self._env_fps)
                            if not self._emit_safe(self._worker_ready, str(c_path), c_env, token, gen):
                                c_path.unlink(missing_ok=True)
                                return True
                            emitted_first = True
                        elif emitted_first and len(pending_pcm) >= min_first_bytes * 2:
                            pcm_bytes = bytes(pending_pcm)
                            pending_pcm.clear()
                            c_path = _write_pcm_wav(pcm_bytes, sample_rate=24000)
                            c_env = _compute_pcm_envelope(pcm_bytes, sample_rate=24000, fps=self._env_fps)
                            if not self._emit_safe(self._worker_chunk_ready, str(c_path), c_env, token, gen):
                                c_path.unlink(missing_ok=True)
                                return True

                    if pending_pcm and not token.is_set() and not self._shutting_down:
                        pcm_bytes = bytes(pending_pcm)
                        c_path = _write_pcm_wav(pcm_bytes, sample_rate=24000)
                        c_env = _compute_pcm_envelope(pcm_bytes, sample_rate=24000, fps=self._env_fps)
                        sig = self._worker_chunk_ready if emitted_first else self._worker_ready
                        if not self._emit_safe(sig, str(c_path), c_env, token, gen):
                            c_path.unlink(missing_ok=True)
                            return True
                        emitted_first = True

                    if full_pcm:
                        self._key_pool.mark_success(key_num, model_name)
                        self._usage.record_gemini(
                            feature="tts",
                            action="speak_stream",
                            model=model_name,
                            key_label=format_key_label(key_num, api_key),
                            status="ok",
                            latency_ms=int((time.monotonic() - t0) * 1000),
                            response=last_chunk,
                        )
                        if len(text) <= 140:
                            with self._client_lock:
                                self._audio_cache[cache_key] = bytes(full_pcm)
                                while len(self._audio_cache) > 32:
                                    self._audio_cache.popitem(last=False)
                        return emitted_first
                except Exception as exc:
                    if token.is_set() or self._shutting_down:
                        return True
                    reason = self._key_pool.mark_failure(key_num, exc, model_name)
                    self._usage.record_gemini(
                        feature="tts",
                        action="speak_stream",
                        model=model_name,
                        key_label=format_key_label(key_num, api_key),
                        status=reason,
                        latency_ms=int((time.monotonic() - t0) * 1000),
                    )
                    if emitted_first:
                        log.warning("Gemini TTS stream interrupted mid-utterance (%s); stopping without replay", reason)
                        return True
        return False
    def _synth_gemini(self, text: str, emotion: str) -> Path | None:
        cache_key = self._gemini_cache_key(text, emotion)
        with self._client_lock:
            cached_pcm = self._audio_cache.get(cache_key)
            if cached_pcm is not None:
                self._audio_cache.move_to_end(cache_key)
                return _write_pcm_wav(cached_pcm, sample_rate=24000)

        try:
            from google.genai import types
        except ImportError:
            return None

        cue = EMOTION_CUES.get(emotion, EMOTION_CUES["warm"])
        speed = float(getattr(self._config.tts, "speed", 1.15) or 1.15)
        pace_hint = (
            f"Speak at a natural, brisk, conversational pace ({speed:.2f}x) with no long pauses."
            if speed >= 1.05
            else "Speak at a natural conversational pace."
        )
        prompt = f"{cue}. {pace_hint}: {text}"
        tts_models: list[str] = []
        for m in (
            self._config.tts.model,
            "gemini-2.5-flash-preview-tts",
        ):
            if m and m not in tts_models:
                tts_models.append(m)

        for model_name in tts_models:
            candidates = self._key_pool.candidates(model_name)
            if not candidates:
                continue
            for key_num, api_key in candidates:
                try:
                    client = self._client_for_key(api_key)
                    response = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_modalities=["AUDIO"],
                            speech_config=types.SpeechConfig(
                                voice_config=types.VoiceConfig(
                                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                        voice_name=self._config.tts.voice_name
                                    )
                                )
                            ),
                            http_options=types.HttpOptions(
                                timeout=max(10_000, int(self._config.tts.timeout_s * 1000))
                            ),
                        ),
                    )
                    parts = response.candidates[0].content.parts
                    audio_bytes = next(
                        (p.inline_data.data for p in parts if getattr(p, "inline_data", None)),
                        None,
                    )
                    if audio_bytes:
                        self._key_pool.mark_success(key_num, model_name)
                        if len(text) <= 140:
                            with self._client_lock:
                                self._audio_cache[cache_key] = audio_bytes
                                while len(self._audio_cache) > 32:
                                    self._audio_cache.popitem(last=False)
                        return _write_pcm_wav(audio_bytes, sample_rate=24000)
                except Exception as exc:
                    self._key_pool.mark_failure(key_num, exc, model_name)
        return None

    def _synth_edge(self, text: str, emotion: str = "warm") -> Path | None:
        path, _ = self._synth_edge_with_envelope(text, emotion)
        return path

    def _synth_edge_with_envelope(self, text: str, emotion: str = "warm") -> tuple[Path | None, list[tuple[float, str]]]:
        cache_key = self._edge_cache_key(text, emotion)
        with self._client_lock:
            cached = self._edge_cache.get(cache_key)
            if cached is not None:
                self._edge_cache.move_to_end(cache_key)
                audio_bytes, env = cached
                fd, name = tempfile.mkstemp(suffix=".mp3", prefix="joe_tts_")
                os.close(fd)
                out = Path(name)
                out.write_bytes(audio_bytes)
                return out, env

        _, pitch = EDGE_PROSODY.get(emotion, EDGE_PROSODY["warm"])
        rate = edge_rate_for_speed(getattr(self._config.tts, "speed", 1.15), emotion)
        try:
            import asyncio

            import edge_tts

            audio_buf = bytearray()
            boundaries: list[tuple[float, float, str]] = []

            async def _run() -> None:
                try:
                    comm = edge_tts.Communicate(
                        text,
                        voice=self._config.tts.edge_voice,
                        rate=rate,
                        pitch=pitch,
                        boundary="WordBoundary",
                    )
                except TypeError:
                    comm = edge_tts.Communicate(
                        text,
                        voice=self._config.tts.edge_voice,
                        rate=rate,
                        pitch=pitch,
                    )
                async for chunk in comm.stream():
                    ctype = chunk.get("type")
                    if ctype == "audio":
                        audio_buf.extend(chunk["data"])
                    elif ctype == "WordBoundary":
                        try:
                            offset_s = float(chunk["offset"]) / 10_000_000.0
                            dur_s = float(chunk["duration"]) / 10_000_000.0
                        except (TypeError,ValueError,KeyError):
                            continue
                        boundaries.append((offset_s, dur_s, str(chunk.get("text") or "")))

            asyncio.run(_run())
            if not audio_buf:
                return None, []

            try:
                env = word_samples(boundaries, self._env_fps)
            except (ValueError, OverflowError):
                env = []
            if not env:
                env = _edge_audio_envelope(bytes(audio_buf),self._env_fps)
            fd, name = tempfile.mkstemp(suffix=".mp3", prefix="joe_tts_")
            os.close(fd)
            out = Path(name)
            raw_bytes = bytes(audio_buf)
            out.write_bytes(raw_bytes)
            if len(text) <= 140:
                with self._client_lock:
                    self._edge_cache[cache_key] = (raw_bytes, env)
                    while len(self._edge_cache) > 48:
                        self._edge_cache.popitem(last=False)
            return out, env
        except Exception as exc:
            log.debug("Edge TTS unavailable: %s", type(exc).__name__)
            return None, []

    def _maybe_prefetch_next(self) -> None:
        """Pre-synthesize the next sentence while the current one plays."""
        if (
            self._prefetch_in_flight
            or not self._sentence_queue
            or self._muted
            or self._shutting_down
        ):
            return
        with self._cancel_lock:
            gen = self._speech_generation
            token = self._active_cancel
        if token is None or token.is_set():
            return
        next_text, next_emo = self._sentence_queue.pop(0)
        self._prefetch_in_flight = True
        self._prefetch_pool.start(
            _SynthJob(lambda: self._synth_prefetch(next_text, next_emo, token, gen))
        )

    def _synth_prefetch(
        self, text: str, emotion: str, token: threading.Event, gen: int
    ) -> None:
        if token.is_set() or self._shutting_down:
            return
        path: Path | None = None
        env: list[tuple[float, str]] = []
        try:
            if self._config.tts.provider == "edge":
                path, env = self._synth_edge_with_envelope(text, emotion)
            elif self._config.tts.provider == "gemini":
                path = self._synth_gemini(text, emotion)

            if path is None and not token.is_set():
                path, env = synthesize(text, gen, self._env_fps)
        except Exception as exc:
            log.debug("Prefetch TTS failed: %s", type(exc).__name__)
            if path is not None:
                path.unlink(missing_ok=True)
            path = None

        if path is None or token.is_set() or self._shutting_down:
            if path is not None:
                path.unlink(missing_ok=True)
            self._emit_safe(self._worker_prefetch_ready, "", [], token, gen, text)
            return

        if not env and path.suffix.lower() == ".wav":
            env = _compute_wav_envelope(path, fps=self._env_fps)
        if not self._emit_safe(self._worker_prefetch_ready, str(path), env, token, gen, text):
            path.unlink(missing_ok=True)

    @pyqtSlot(str, object, object, int, str)
    def _on_prefetch_ready(
        self, path_str: str, envelope: object, token: threading.Event, gen: int, text: str
    ) -> None:
        with self._cancel_lock:
            stale = gen != self._speech_generation
        if stale:
            if path_str:
                Path(path_str).unlink(missing_ok=True)
            return
        self._prefetch_in_flight = False
        if token.is_set() or self._shutting_down or self._muted:
            if path_str:
                Path(path_str).unlink(missing_ok=True)
            return
        if path_str:
            env_list = envelope if isinstance(envelope, list) else []
            self._prefetched_queue.append((Path(path_str), env_list, text))
        else:
            self.failed.emit("Next speech segment unavailable")
        if self._current_file is None:
            self._advance_or_finish()

    @pyqtSlot(int)
    def _on_stream_done(self, gen: int) -> None:
        if gen != self._speech_generation or not self._stream_open:
            return
        self._stream_open = False
        if self._current_file is None:
            self._advance_or_finish()

    def _refresh_device(self):
        device = QMediaDevices.defaultAudioOutput()
        if not device.isNull() and device.id() != self._output.device().id():
            self._output.setDevice(device)

    def _load_source(self, path):
        template = getattr(self._envelope, "timeline", None)
        if template is None:
            self.timeline = Timeline(path, round(len(self._envelope)*1000/self._env_fps),
                                     self._speech_generation, estimated=True)
        elif template.estimated:
            self.timeline = replace(template, source=path, generation=self._speech_generation)
        else:
            self.timeline = template
        self._clock_position = 0
        self._clock_changed = time.monotonic()
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._level_timer.start()

    # UI thread playback

    @pyqtSlot(str, object, object, int)
    def _play_file(self, path_str: str, envelope: object, token: threading.Event, gen: int) -> None:
        path = Path(path_str)
        with self._cancel_lock:
            stale = gen != self._speech_generation
        if stale or token.is_set() or self._shutting_down or self._muted:
            path.unlink(missing_ok=True)
            return
        self._cleanup_file()
        self._current_file = path
        self._envelope = envelope if isinstance(envelope, list) else []
        default_out = QMediaDevices.defaultAudioOutput()
        if not default_out.isNull():
            self._output.setDevice(default_out)
        self._load_source(path)
        self.started.emit()
        self._player.play()
        self._maybe_prefetch_next()

    @pyqtSlot(str, object, object, int)
    def _on_worker_chunk_ready(self, path_str: str, envelope: object, token: threading.Event, gen: int) -> None:
        path = Path(path_str)
        with self._cancel_lock:
            stale = gen != self._speech_generation
        if stale or token.is_set() or self._shutting_down or self._muted:
            path.unlink(missing_ok=True)
            return
        env_list = envelope if isinstance(envelope, list) else []
        self._chunk_queue.append((path, env_list))
        if self._current_file is None:
            self._advance_or_finish()

    def _emit_speech_level(self) -> None:
        pos_ms = max(0, int(self._player.position()))
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PausedState or pos_ms != self._clock_position:
            self._clock_position = pos_ms
            self._clock_changed = time.monotonic()
        elif time.monotonic() - self._clock_changed > 10:
            self.stop()
            self.failed.emit("Audio playback stalled")
            self.finished.emit()
            return
        if not self._envelope:
            return
        dur_ms = max(0, int(self._player.duration()))
        timeline = self.timeline
        if timeline is None or timeline.generation != self._speech_generation or timeline.cancelled:
            return
        if dur_ms:
            timeline.duration = dur_ms
        state = self._player.playbackState()
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        status = "playing" if playing and pos_ms else "buffering"
        if state == QMediaPlayer.PlaybackState.PausedState:
            status = "paused"
        controls = timeline.sample(self._speech_generation, pos_ms, status)
        if status != "playing":
            return
        self.playback_progress.emit(pos_ms, dur_ms)
        idx = int(pos_ms * self._env_fps / 1000.0)
        if 0 <= idx < len(self._envelope):
            item = self._envelope[idx]
            if isinstance(item, tuple):
                lvl, shape = float(item[0]), str(item[1])
            else:
                lvl = float(item)
                shape = _mouth_shape_from_rms(lvl)
            self.speech_level_changed.emit(lvl)
            self.speech_frame_changed.emit(lvl, shape)
            if not timeline.cues:
                controls = _audio_controls(self._envelope,idx)
            self.articulation.emit(controls)
        else:
            self.speech_level_changed.emit(0.0)
            self.speech_frame_changed.emit(0.0, "closed")
            self.articulation.emit(REST)

    @pyqtSlot(str, object, int)
    def _on_synth_failed(self, message: str, token: threading.Event, gen: int) -> None:
        with self._cancel_lock:
            stale = gen != self._speech_generation
        if stale or token.is_set() or self._shutting_down:
            return
        self._stream_open = False
        self._sentence_queue.clear()
        self.failed.emit(message)
        self.finished.emit()

    def _advance_or_finish(self) -> None:
        if self._chunk_queue and not self._muted and not self._shutting_down:
            next_path, next_env = self._chunk_queue.pop(0)
            self._current_file = next_path
            self._envelope = next_env
            self._load_source(next_path)
            self._player.play()
            return
        # A quiet gap is not the end of the turn. Producers resume playback.
        if self._stream_open or self._prefetch_in_flight:
            return
        if self._prefetched_queue and not self._muted and not self._shutting_down:
            next_path, next_env, next_text = self._prefetched_queue.pop(0)
            self._current_file = next_path
            self._current_text = next_text
            self._envelope = next_env
            self._load_source(next_path)
            self._player.play()
            self._maybe_prefetch_next()
            return
        if self._sentence_queue and not self._muted and not self._shutting_down:
            next_text, next_emo = self._sentence_queue.pop(0)
            self._enqueue_utterance(next_text, next_emo)
            return
        self.finished.emit()

    def _on_media_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._current_file is not None:
            # Windows can finish stopping the old source *after* EndOfMedia.
            # Let Qt unwind before replacing it, and reject superseded callbacks.
            source = self._current_file
            self.after_tail(0, lambda: self._complete_source(source))

    def _complete_source(self, source: Path) -> None:
        if source is self._current_file:
            self._cleanup_file()
            self._advance_or_finish()

    def _on_media_error(self, _error: QMediaPlayer.Error, message: str) -> None:
        if self._current_file is None:
            return
        if self.timeline:
            self.timeline.state = "failed"
        log.warning("TTS playback error: %s", _error.name)
        source = self._current_file
        self.after_tail(0, lambda: self._complete_source(source))
        self.failed.emit("Speech playback failed")

    def _retry_pending_unlinks(self) -> None:
        pending = getattr(self, "_pending_unlink", [])
        if not pending:
            return
        still_locked: list[Path] = []
        for p in pending:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                still_locked.append(p)
        self._pending_unlink = still_locked

    def _cleanup_file(self) -> None:
        self._level_timer.stop()
        if self.timeline is not None:
            if self.timeline.generation != self._speech_generation:
                self.timeline.cancel()
            elif self.timeline.state != "failed":
                self.timeline.state = "ended"
            self.timeline = None
        self.articulation.emit(REST)
        self._envelope = []
        self.speech_level_changed.emit(0.0)
        self.speech_frame_changed.emit(0.0, "closed")
        self._retry_pending_unlinks()
        path = self._current_file
        self._current_file = None
        if path is not None:
            self._player.setSource(QUrl())
            try:
                path.unlink(missing_ok=True)
            except OSError:
                log.debug("Could not remove temp TTS file %s yet", path)
                if not hasattr(self, "_pending_unlink"):
                    self._pending_unlink = []
                self._pending_unlink.append(path)


def _mouth_shape_from_rms(rms: float) -> str:
    if rms < 0.08:
        return "closed"
    if rms < 0.35:
        return "small"
    if rms < 0.68:
        return "o"
    return "wide"


def _compute_pcm_envelope(pcm_bytes: bytes, sample_rate: int = 24000, fps: int = 75) -> list[tuple[float, str]]:
    """Extract normalized 0.0-1.0 RMS + 3-band spectral mouth shape at `fps` (60-100 Hz)."""
    if not pcm_bytes or sample_rate <= 0:
        return []
    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    hop = max(1, int(sample_rate / fps))
    usable = (samples.size // hop) * hop
    if usable == 0:
        return []
    blocks = samples[:usable].reshape(-1, hop)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1))
    peak = float(np.percentile(rms, 95)) if rms.size else 1.0
    scale = max(peak, 0.04)
    norm = np.clip(rms / scale, 0.0, 1.0)

    # 3-band FFT formant heuristic per frame (low <650Hz, mid 650-2200Hz, high >2200Hz)
    freqs = np.fft.rfftfreq(hop, d=1.0 / float(sample_rate))
    low_mask = freqs < 650.0
    mid_mask = (freqs >= 650.0) & (freqs < 2200.0)
    high_mask = freqs >= 2200.0

    spec = np.abs(np.fft.rfft(blocks, axis=1))
    low_e = spec[:, low_mask].mean(axis=1) if np.any(low_mask) else np.zeros_like(norm)
    mid_e = spec[:, mid_mask].mean(axis=1) if np.any(mid_mask) else np.zeros_like(norm)
    high_e = spec[:, high_mask].mean(axis=1) if np.any(high_mask) else np.zeros_like(norm)

    out: list[tuple[float, str]] = []
    for idx in range(norm.size):
        lvl = round(float(norm[idx]), 3)
        if lvl < 0.08:
            shape = "closed"
        elif low_e[idx] > mid_e[idx] * 1.45 and lvl > 0.25:
            shape = "o"
        elif lvl >= 0.55 or (mid_e[idx] > low_e[idx] and lvl >= 0.35):
            shape = "wide"
        elif high_e[idx] > mid_e[idx] and lvl < 0.25:
            shape = "small"
        else:
            shape = "small"
        out.append((lvl, shape))
    return out


def _edge_audio_envelope(data: bytes, fps: int) -> list[tuple[float, str]]:
    """Worker-only fallback for MP3 streams without usable word timings."""
    try:
        import imageio_ffmpeg

        decoded = subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-v","error","-nostdin",
             "-protocol_whitelist","pipe","-f","mp3","-i","pipe:0",
             "-t","180","-ac","1","-ar","24000","-f","s16le","pipe:1"],
            input=data,capture_output=True,check=True,timeout=8,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
        )
        return _compute_pcm_envelope(decoded.stdout,24000,fps)
    except (ImportError, RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("Cannot extract Edge speech timing (%s)",type(exc).__name__)
        return []


def _audio_controls(frames,index):
    """A short symmetric filter avoids jitter without delaying the media clock."""
    def controls(frame):
        if isinstance(frame,tuple):
            level,shape=frame
        else:
            level=float(frame)
            shape=_mouth_shape_from_rms(level)
        if shape=="closed" or level<.08:
            return REST
        return (min(.76,level*.83),.72 if shape=="o" else 0.,
                .55 if shape=="wide" else 0.,0.)

    center=controls(frames[index])
    if center==REST:
        return REST
    before=controls(frames[index-1]) if index else REST
    after=controls(frames[index+1]) if index+1<len(frames) else REST
    return tuple((a+2*b+c)/4 for a,b,c in zip(before,center,after,strict=True))


def _compute_wav_envelope(path: Path, fps: int = 75) -> list[tuple[float, str]]:
    """Extract normalized 0.0-1.0 speech amplitude + mouth-shape envelope at `fps`."""
    try:
        with wave.open(str(path), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
        return _compute_pcm_envelope(frames, sample_rate=rate, fps=fps)
    except Exception:
        return []


def _write_pcm_wav(pcm_bytes: bytes, sample_rate: int = 24000) -> Path:
    fd, name = tempfile.mkstemp(suffix=".wav", prefix="joe_tts_")
    os.close(fd)
    path = Path(name)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm_bytes)
    return path
