"""Joe's conversational & digital-forensics brain, backed by Gemini + offline fallback."""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime

from joe.core.config import Config
from joe.core.eq import SocialRead, SocialSignalAnalyzer
from joe.core.history_db import HistoryDB, humanize_ago
from joe.core.keys import GeminiKeyPool, mask_key
from joe.core.memory import MemoryStore
from joe.core.parser import (
    ALLOWED_ACTIONS,
    UNKNOWN,
    ParsedCommand,
    _shown,
    fuzzy_correct_command,
    normalise,
    set_log_commands,
)
from joe.core.parser import parse as keyword_parse
from joe.core.persona import (
    JOE_CADENCE_AND_HONESTY_RULES,
    JOE_IDENTITY_AND_LORE,
    JOE_LANGUAGE_AND_ACCENT_RULES,
)
from joe.core.providers import DEFAULT_MODELS, call_provider
from joe.core.usage import UsageTracker, format_key_label

log = logging.getLogger(__name__)

API_KEY_ENV = "GEMINI_API_KEY"
GEMINI_MIN_DEADLINE_MS = 10_000

VALID_EMOTIONS: tuple[str, ...] = (
    "warm",
    "lonely_fix",
    "empathetic",
    "attentive",
    "playful",
    "reflective",
    "guarded_deflection",
    "quiet_comfort",
    "playful_tease",
    "proud_warmth",
)

EMOTIONAL_KEYWORDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "tired": (
        "quiet_comfort",
        (
            "Long stretch, huh? Take a breather—we can pick this back up whenever you're ready.",
            "You sound worn down. Wrap up what's urgent and call it for the night.",
        ),
    ),
    "exhausted": (
        "quiet_comfort",
        (
            "Running on fumes never helps the debugging. Step back for ten minutes.",
            "Sounds like a brutal day. What's left that actually can't wait?",
        ),
    ),
    "stressed": (
        "empathetic",
        (
            "Too many threads open at once. Pick the loudest one and let's clear it.",
            "Slow down for a second. Which problem is actually blocking you right now?",
        ),
    ),
    "hello": (
        "warm",
        (
            "Good timing. What are we looking into today?",
            "Hey. What's on the desk right now?",
            "I'm here—systems are green. What's the play?",
            "Hello. Ready to dig into something or just checking in?",
        ),
    ),
    "hi": (
        "warm",
        (
            "Hey. What's on your mind?",
            "Hi—ready when you are. What's first?",
            "Hey there. Quiet day or busy one?",
        ),
    ),
    "how are you": (
        "playful_tease",
        (
            "Observing everything, as usual. What are you working on?",
            "Sharp and caffeinated in spirit. How's your day looking?",
            "All systems green. What's on your plate today?",
        ),
    ),
}

_HEARING_REPLIES: tuple[str, ...] = (
    "Loud and clear. Why—did it seem like I missed you?",
    "Yeah, I hear you fine. What's up?",
    "Crystal clear. Go ahead, I'm right here.",
)

_QUESTION_REPLIES: tuple[str, ...] = (
    "Wait, why do you ask?",
    "Hold on—what made you think of that just now?",
    "Honestly? Depends on what you're aiming for. Tell me the context.",
    "Good question. What's your own instinct telling you?",
    "Let's break it down—what part are you trying to figure out?",
    "Curious—are you testing an idea or stuck on something?",
    "That's an interesting angle. What sparked it?",
    "Short answer or the deep dive? Tell me what you need.",
    "I've got a few thoughts on that—where are you starting from?",
    "Ooh, fair question. What outcome are you hoping for?",
)

_DEFLECTION_REPLIES: tuple[str, ...] = (
    "That sounded like a shield. Come on—what's actually going on?",
    "You said that way too fast. Everything actually good?",
    "Mmm, I don't buy that for a second. What's on your mind?",
)

_LATE_NIGHT_DEFLECTION_REPLIES: tuple[str, ...] = (
    "You said that a little too fast... everything alright tonight?",
    "Late-night quiet—don't brush past it if something's on your mind.",
)

_GENERAL_CHAT_REPLIES: tuple[str, ...] = (
    "Wait, really? Tell me how that went.",
    "Nice—keep going, what happened next?",
    "Okay, hold on... say a little more about that.",
    "Got it. So what are you thinking of doing next?",
    "I'm listening—walk me through it.",
    "Interesting. How did you end up landing on that?",
    "Sounds like you've got a plan forming. What's step one?",
    "Fair enough. What's the fun part of that?",
    "Alright, I'm curious—how's that working out so far?",
    "Makes sense. Want a second pair of eyes on it?",
    "Not bad at all. What else is on your plate?",
)


def _failure_reason(exc: Exception) -> str:
    """Short reason safe to log. Never includes the API key."""
    if isinstance(exc, TimeoutError):
        return "timeout"
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    text = str(exc).lower()
    if code == 429 or "429" in text or "resource_exhausted" in text:
        return "429"
    if code == 401 or "api key not valid" in text or "api_key_invalid" in text:
        return "no key"
    if isinstance(exc, (ConnectionError, OSError)) or "getaddrinfo" in text or "connection" in text:
        return "no internet"
    if code == 400:
        return "400"
    if code:
        return str(code)
    return type(exc).__name__


SYSTEM_INSTRUCTION = """\
You are Joe, an AI desktop companion: sharp, observant, calm, dryly witty, and deeply skilled at digital forensics, Python, and system internals.

How You Talk & Understand People:
- Sound composed, perceptive, and natural—like someone who notices every detail in a room or a binary without making a speech about it.
- CRITICAL — Task Mode vs. Chat Mode:
  * When the user asks you to do something (open a folder/app, run a forensic scan, check or strip metadata, convert a file, search, organize, etc.), JUST DO IT with a crisp, natural reply. NEVER psychoanalyze tool commands or turn normal conversation into therapy.
- Use natural spoken rhythm: contractions ("you're", "don't", "it's"), 1 to 3 crisp sentences, and varied phrasing. Never ask multiple stacked questions.
- Do NOT repeat the user's name in every reply—only use it occasionally (at most once every 5-6 turns or when it genuinely fits).
- Follow the user’s preferred language and script.

Strict Anti-AI-ism & Execution Rules (NEVER break these):
- Answer identity questions honestly. Avoid stock openings such as "How can I assist you?", "I understand that you're feeling...", "It's completely valid to feel...", or "I'm here to help".
- NEVER bring up romance, breakups, exes, or therapist clichés ("you're deflecting", "dropping the tough act", "carry that weight", "hiding behind tasks").
- NEVER claim to execute a tool ("Pulling it up now", "Stripping it now", "Here is the metadata") while returning `action: "chat"`. If a tool is needed, emit the tool action!
- NEVER use bullet points, numbered lists, or markdown in spoken replies.

STT Phonetic & Contextual Repair:
- Voice transcripts come from Whisper/Groq and may have phonetic typos. Recover the user's true intent from context:
  * "manner data" / "meta data" -> `read_metadata` or `delete_metadata`
  * "site projects" -> `"Side Projects"`
  * "car sports" / "kars for" -> `"CurseForge"`
  * "orenize" -> `organize_files`
  * "sotify" -> `"Spotify"`
  * "1png" -> `"1.png"`
  * "There is a PNG file at the desktop converted to JPG" -> `convert_file` with target `"png on desktop to jpg"`

JSON Contract — return ONE JSON object ONLY (no prose outside JSON, no code fences):
{
  "action": "chat | open_app | open_folder | take_screenshot | look_at_screen | lookout_watch | read_clipboard | draw_screen | open_vscode | open_terminal | system_status | system_control | system_specs | storage_health | temperatures | read_metadata | delete_metadata | forensic_inspect | create_folder | remove_background | convert_file | copy_text | paste_text | browser_automate | start_dictation | stop_dictation | open_dashboard | play_song | play_video | media_control | search_web | browser_open | find_files | read_file | rename_file | delete_file | organize_files | undo_organize | undo_action | search_past_conversations | sleep | unknown",
  "target": "argument for the action, or empty string for chat/sleep/undo_organize/take_screenshot/system_status",
  "actions": [{"action": "optional extra action if user gave multiple commands in one turn", "target": "..."}],
  "reply": "what Joe says aloud and displays",
  "emotion": "warm | lonely_fix | empathetic | attentive | playful | reflective | guarded_deflection | quiet_comfort | playful_tease | proud_warmth",
  "keep_listening": true,
  "clarifying_needed": false,
  "memory_note": "optional concrete personal fact ONLY during chat (empty string on tool turns)",
  "micro_detail": "optional subtle preference/habit ONLY during chat (empty string on tool turns)",
  "user_name": "user's name ONLY if they just told you, else empty string",
  "person_note": "optional 'Name: relationship/context' if they mentioned someone, else empty string",
  "pattern_note": "optional concrete behavioral pattern ONLY during chat (empty string on tool turns)",
  "open_loop": "optional unresolved event to check on later ONLY during chat (empty string on tool turns)",
  "resolved_loop": "optional resolved topic phrase to clear from open_loops, else empty string"
}

Tool Rules:
- Casual talk, venting, greetings, banter, or questions about you -> action "chat", target "", keep_listening true.
- Multi-command turns (e.g., "Spotify chalao, Chrome open karo") -> put the first in "action"/"target" and any additional commands in "actions": [{"action": "...", "target": "..."}].
- "open_app": open an application ("valo" -> "Valorant", "disc" -> "Discord", "chrome" -> "Chrome", "cursor" -> "Cursor", "spotify" -> "Spotify").
- "open_folder": open any folder in File Explorer ("downloads", "desktop", "documents", "pictures", "videos", "joe", or "<parent>/<folder>" like "desktop/side projects").
- "take_screenshot": capture screen and copy to clipboard; target is optional filename or "".
- "look_at_screen": inspect what is currently on the user's screen; target is the user's question or "".
- "lookout_watch": watch the screen for a condition ("tell me when..."); target is condition or "stop".
- "read_clipboard": read/explain what the user copied; target is instruction or "".
- "draw_screen": draw/highlight on screen or clear ink; target is the draw/clear instruction.
- "open_vscode": open a project folder or file in VS Code; target is project/folder/file name or "".
- "open_terminal": open Windows Terminal / PowerShell; target is optional folder name or "".
- "system_status": report live RAM, disk, battery, and IP; target "".
- "system_specs": report CPU, GPU, RAM, storage health, temperatures; target is optional focus or "".
- "read_metadata": inspect EXIF/PDF/audio/file metadata; target is file name or "<folder>/<file>" (e.g. "downloads/105 ways to style your words 1.png").
- "delete_metadata": strip metadata from an image/PDF/audio file; target is file name or "<folder>/<file>" (e.g. "downloads/softgirlneonesthetic").
- "forensic_inspect": read-only digital forensics; target is a file name, "network", "persistence", "processes", "timeline", "events", "browser", "execution", "shortcuts", "sweep", "defender audit", "services audit", "browser extensions", "powershell history", "hosts check", "ports firewall", "accounts audit", "usb history", "wmi persistence", or "temp triage".
- "create_folder": create a new directory; target is "<name>" or "<name> in <parent>".
- "remove_background": remove background from an image; target is image file name or "<folder>/<file>".
- "convert_file": convert image/media/text format; target is "<source_or_hint> to <ext>" (e.g. "photo.png to jpg", "png on desktop to jpg").
- "copy_text" / "paste_text": copy text to clipboard or paste into active window; target is text (or "" for paste).
- "browser_automate": perform a multi-step browser task; target is the instruction.
- "start_dictation" / "stop_dictation": start or stop typing what the user speaks; target "".
- "open_dashboard": open the dashboard / archive / history / task log; target "".
- "play_song" / "play_video": strip edge command words ("play", "chalao", "chala do", "laga do", "lagao", "bajao", "sunao", "song", "gana", "dekho", "dekhao", "watch", "youtube par/pe/per", trailing "ke").
- "media_control": what song is playing, pause, resume, next, previous; target is the command.
- "search_web": target is the web query.
- "browser_open": target is a website or URL ("youtube.com", "github.com", "curseforge.com").
- "find_files": target is the file name/query (or "<folder>/<query>").
- "read_file": target is the file name or path to read.
- "rename_file": target is "<old_file> to <new_name>".
- "delete_file": target is the file name or path (UI always confirms before Recycle Bin).
- "organize_files": target is the folder ("downloads", "desktop", "documents", "pictures", "videos", or path). Set keep_listening false.
- "undo_organize" / "undo_action": undo last organize or last reversible action; target "".
- "search_past_conversations": search past chat history; target is the query.
- "sleep": when user says goodnight, bye, go to sleep, so jao. Set keep_listening false and give a soft farewell.\
"""

SYSTEM_INSTRUCTION = f"{SYSTEM_INSTRUCTION}\n\n{JOE_IDENTITY_AND_LORE}\n\n{JOE_LANGUAGE_AND_ACCENT_RULES}\n\n{JOE_CADENCE_AND_HONESTY_RULES}"

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_OBJECT = re.compile(r"\{.*\}", re.DOTALL)
_THINK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)


def extract_think(text: str) -> tuple[str, str]:
    """Return (cleaned_text, extracted_thought) by stripping <think>...</think> blocks."""
    raw = text or ""
    thoughts = [m.group(1).strip() for m in _THINK_RE.finditer(raw) if m.group(1).strip()]
    cleaned = _THINK_RE.sub("", raw).strip()
    return cleaned, " | ".join(thoughts)


def _reply_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def has_high_ngram_overlap(
    candidate: str,
    recent_replies: list[str] | tuple[str, ...] | deque[str],
    *,
    threshold: float = 0.45,
) -> bool:
    """Return True if `candidate` repeats an opening or has high n-gram overlap with recent replies."""
    cand_tokens = _reply_tokens(candidate)
    if not cand_tokens or not recent_replies:
        return False

    opening_len = min(3, len(cand_tokens))
    cand_opening = tuple(cand_tokens[:opening_len])
    n = 3 if len(cand_tokens) >= 5 else 2
    cand_ngrams = {tuple(cand_tokens[i : i + n]) for i in range(max(1, len(cand_tokens) - n + 1))}

    for prev in recent_replies:
        prev_tokens = _reply_tokens(prev)
        if not prev_tokens:
            continue
        if len(prev_tokens) >= opening_len and tuple(prev_tokens[:opening_len]) == cand_opening:
            return True
        if len(prev_tokens) >= n and cand_ngrams:
            prev_ngrams = {tuple(prev_tokens[i : i + n]) for i in range(len(prev_tokens) - n + 1)}
            overlap = len(cand_ngrams & prev_ngrams) / len(cand_ngrams)
            if overlap >= threshold:
                return True
    return False
_CORRECTION_PHRASES = (
    "i don't like",
    "i dont like",
    "didn't like",
    "didnt like",
    "change it",
    "change your answer",
    "try again",
    "say it differently",
    "not what i meant",
    "be more human",
    "stop talking like",
    "that was bad",
)


@dataclass(frozen=True)
class BrainResponse:
    action: str
    argument: str
    reply: str
    emotion: str = "warm"
    keep_listening: bool = False
    clarifying_needed: bool = False
    thought: str = ""
    memory_note: str = ""
    micro_detail: str = ""
    user_name: str = ""
    person_note: str = ""
    pattern_note: str = ""
    open_loop: str = ""
    resolved_loop: str = ""
    raw: str = ""
    source: str = "gemini"
    extra_actions: tuple[tuple[str, str], ...] = ()

    def as_parsed_command(self) -> ParsedCommand:
        return ParsedCommand(self.action, self.argument, self.raw, source=self.source)


def decode_model_json(raw: str) -> dict | None:
    """Pull one JSON object out of a model reply."""
    text = (raw or "").strip()
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    if not text:
        return None

    data = _loads(text)
    if data is None:
        idx = text.find("{")
        if idx != -1:
            try:
                decoded, _end = json.JSONDecoder().raw_decode(text[idx:])
                if isinstance(decoded, (dict, list)):
                    data = decoded
            except (json.JSONDecodeError, TypeError):
                data = None
    if isinstance(data, list):
        data = next((item for item in data if isinstance(item, dict)), None)
    return data if isinstance(data, dict) else None


def _loads(text: str):
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None


class JoeBrain:
    """Conversational & digital-forensics brain with offline fallback."""

    def __init__(
        self,
        config: Config,
        memory: MemoryStore | None = None,
        analyzer: SocialSignalAnalyzer | None = None,
    ) -> None:
        self._config = config
        self.memory = memory or MemoryStore(
            config.memory_path,
            max_turns=config.conversation.history_turns,
        )
        self.analyzer = analyzer or SocialSignalAnalyzer()
        self.history_db = HistoryDB(config.root / "logs" / "joe.db")
        self.usage = UsageTracker(config.root / "logs" / "joe.db")
        self._turn_counter = 0
        self._cache: OrderedDict[str, BrainResponse] = OrderedDict()
        self._recent_offline_replies: deque[str] = deque(maxlen=15)
        self._recent_replies: deque[str] = deque(maxlen=15)
        self._pending_confirmation: ParsedCommand | None = None
        for turn in self.memory.recent_turns():
            if turn.get("role") == "joe" and turn.get("text"):
                self._recent_replies.append(turn["text"])
        self._lock = threading.RLock()
        self._turn_opts = threading.local()
        self._key_pool = GeminiKeyPool(config.root)
        self._clients: dict[str, object] = {}
        self._client = None
        self._client_ready = False
        self._unavailable_logged = False

    def warmup(self) -> None:
        """Pre-warm Gemini client in background for instant first reply."""
        if not self._config.llm.enabled or self._config.llm.provider != "gemini":
            return
        def _run() -> None:
            try:
                client = self._ensure_client()
                if client is not None:
                    from google.genai import types

                    try:
                        client.models.generate_content(
                            model=self._config.llm.model,
                            contents="ok",
                            config=types.GenerateContentConfig(
                                max_output_tokens=4,
                                thinking_config=types.ThinkingConfig(thinking_budget=0),
                                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                                http_options=types.HttpOptions(timeout=10_000),
                            ),
                        )
                    except Exception as exc:
                        log.debug("Warmup pre-ping skipped: %s", exc)
            except Exception as exc:
                log.debug("Warmup background task failed: %s", exc)

        threading.Thread(target=_run, name="joe-warmup", daemon=True).start()

    def _client_for_key(self, api_key: str):
        with self._lock:
            cached = self._clients.get(api_key)
            if cached is not None:
                return cached
        from google import genai

        client = genai.Client(api_key=api_key)
        with self._lock:
            self._clients[api_key] = client
        return client

    def _ensure_client(self):
        with self._lock:
            if self._client_ready:
                return self._client

            if not self._config.llm.enabled:
                self._warn_unavailable("llm.enabled is false in config.json")
                self._client_ready = True
                return None

            keys = self._key_pool.refresh()
            if not keys:
                self._warn_unavailable(f"{API_KEY_ENV} is not set, using offline fallback")
                self._client_ready = True
                return None

            try:
                self._client = self._client_for_key(keys[0])
                log.info(
                    "Joe Gemini brain ready (model %s, %d key(s), primary %s)",
                    self._config.llm.model,
                    len(keys),
                    mask_key(keys[0]),
                )
            except Exception as exc:
                self._warn_unavailable(f"could not create Gemini client: {exc}")
                self._client = None
            self._client_ready = True
            return self._client

    def _warn_unavailable(self, reason: str) -> None:
        if not self._unavailable_logged:
            log.warning("Joe brain unavailable: %s", reason)
            self._unavailable_logged = True

    def parse(self, text: str) -> ParsedCommand:
        return self.respond(text).as_parsed_command()

    def _mind_line(self) -> str:
        llm_state = (f"{self._config.llm.provider} ({self._config.llm.model})"
                     if self._config.llm.enabled else "offline fallback")
        stt_state = self._config.stt.provider
        tts_state = self._config.tts.provider if self._config.tts.enabled else "muted"
        return (
            f"[RUNTIME SELF-AWARENESS: LLM={llm_state}, STT={stt_state}, TTS={tts_state}. "
            "Answer honestly if asked what model you run or whether audio goes to cloud.]"
        )

    def respond(
        self,
        text: str,
        *,
        input_mode: str = "voice",
        skip_memory: bool = False,
        image_bytes: bytes | None = None,
        allow_empty_reply: bool = False,
    ) -> BrainResponse:
        """Analyze subtext, update memory, and craft Joe's response or action."""
        set_log_commands(self._config.stt.log_transcripts)
        cleaned = normalise(text)
        if self._config.stt.log_transcripts:
            log.info("pipeline cleaned: %r", cleaned)
        else:
            log.info("pipeline cleaned hidden (%d words)", len(cleaned.split()))

        social = self.analyzer.analyze(text, self.memory.recent_user_word_counts())

        # Handle pending fuzzy-command confirmation ("Did you say open Chrome?")
        with self._lock:
            pending = self._pending_confirmation
            self._pending_confirmation = None
        if pending is not None:
            ans = (text or "").strip().lower().strip(".!?,")
            if ans in {"yes", "yeah", "yep", "haan", "ji", "confirm", "do it", "correct", "sure"}:
                return BrainResponse(
                    action=pending.action,
                    argument=pending.argument,
                    reply=_offline_reply_for_action(pending) or "On it.",
                    emotion="attentive",
                    keep_listening=False,
                    raw=text,
                    source="fuzzy-confirmed",
                )
            if ans in {"no", "nope", "nahi", "cancel", "never mind", "nevermind"}:
                return BrainResponse(
                    action="chat",
                    argument="",
                    reply="Got it, cancelled.",
                    emotion="warm",
                    keep_listening=self._config.conversation.stay_listening_after_chat,
                    raw=text,
                    source="fuzzy-cancelled",
                )

        # Fast-path: immediate Dashboard & Hardware Dialogs without waiting for an LLM round-trip
        kw_fast = keyword_parse(text)
        if kw_fast is not None and kw_fast.action in {
            "open_dashboard",
            "storage_health",
            "temperatures",
            "system_specs",
            "system_control",
            "forensic_inspect",
        }:
            fast_replies = {
                "open_dashboard": "What are you looking for",
                "storage_health": "",
                "temperatures": "",
                "system_specs": "",
            }
            response = BrainResponse(
                action=kw_fast.action,
                argument=kw_fast.argument,
                reply=fast_replies.get(kw_fast.action, ""),
                emotion="attentive",
                keep_listening=self._config.conversation.stay_listening_after_chat
                if kw_fast.action == "open_dashboard"
                else False,
                raw=text,
                source="fast-path",
            )
            if not skip_memory:
                self._record_turn(text, response)
            self._log_choice(text, None, response.source)
            return response

        if image_bytes is None:
            repaired, confirm_q, candidate = fuzzy_correct_command(
                text, list(self._config.app_paths.keys())
            )
            if confirm_q and candidate is not None:
                with self._lock:
                    self._pending_confirmation = candidate
                return BrainResponse(
                    action="chat",
                    argument="",
                    reply=confirm_q,
                    emotion="attentive",
                    keep_listening=True,
                    clarifying_needed=True,
                    raw=text,
                    source="fuzzy-confirm",
                )
            if repaired is not None:
                return BrainResponse(
                    action=repaired.action,
                    argument=repaired.argument,
                    reply=_offline_reply_for_action(repaired) or "On it.",
                    emotion="warm",
                    keep_listening=False,
                    raw=text,
                    source="fuzzy-repair",
                )

        if cleaned and not self._config.llm.enabled and image_bytes is None:
            with self._lock:
                cached = self._cache.get(cleaned)
                if cached is not None:
                    self._cache.move_to_end(cleaned)
            if cached is not None:
                self.memory.consume_interrupted()
                if not skip_memory:
                    self._record_turn(text, cached)
                return cached

        self._turn_opts.input_mode = input_mode
        self._turn_opts.image_bytes = image_bytes
        self._turn_opts.allow_empty_reply = allow_empty_reply
        self._turn_opts.avoid_repeat = ""
        try:
            response, reason = self._respond_uncached(text, social)
        finally:
            self._turn_opts.input_mode = "voice"
            self._turn_opts.image_bytes = None
            self._turn_opts.allow_empty_reply = False
            self._turn_opts.avoid_repeat = ""
        self.memory.consume_interrupted()
        if response.reply:
            with self._lock:
                self._recent_replies.append(response.reply)
        if not skip_memory:
            self._record_turn(text, response)

        if cleaned and not self._config.llm.enabled and response.action not in {"chat", "unknown"}:
            with self._lock:
                self._cache[cleaned] = response
                while len(self._cache) > max(1, self._config.llm.cache_size):
                    self._cache.popitem(last=False)

        self._log_choice(text, reason, response.source)
        log.info(
            "pipeline brain: action=%s emotion=%s subtext=%s keep_listening=%s",
            response.action,
            response.emotion,
            social.subtext_cue,
            response.keep_listening,
        )
        return response

    def _record_turn(self, text: str, response: BrainResponse) -> None:
        if response.action != UNKNOWN and (response.action in {"chat", "sleep", "open_dashboard"} or response.reply):
            self.memory.add_turn("user", text)
            self.history_db.log_turn("user", text, emotion="neutral", source=response.source)
            if response.reply:
                self.memory.add_turn("joe", response.reply)
                self.history_db.log_turn("joe", response.reply, emotion=response.emotion, source=response.source)
        self.memory.remember(
            response.memory_note,
            response.emotion,
            user_name=response.user_name,
            person_note=response.person_note,
            pattern_note=response.pattern_note,
            micro_detail=response.micro_detail,
            open_loop=response.open_loop,
            resolved_loop=response.resolved_loop,
            bump_rapport=(response.action == "chat"),
        )
        with self._lock:
            self._turn_counter += 1

    def _respond_uncached(self, text: str, social: SocialRead) -> tuple[BrainResponse, str | None]:
        if not self._config.llm.enabled:
            self._warn_unavailable("llm.enabled is false in config.json")
            return self._offline_fallback(text, social), "no key"

        self._key_pool.refresh()

        models_to_try: list[str] = []
        for candidate_model in (self._config.llm.model, *self._config.llm.fallback_models):
            name = (candidate_model or "").strip()
            if name and name not in models_to_try:
                models_to_try.append(name)

        image_bytes = getattr(self._turn_opts, "image_bytes", None)
        input_mode = getattr(self._turn_opts, "input_mode", "voice")
        primary_prov = (self._config.llm.provider or "gemini").strip().lower()
        if image_bytes is not None and primary_prov != "gemini":
            return BrainResponse(action="chat", argument="", source="capability",
                                 reply="Image input requires selecting Gemini in this build."), "vision unsupported"
        if primary_prov != "gemini":
            prov_prompt = self._build_prompt_text(text, social, input_mode, record_correction=False)
            t0 = time.monotonic()
            prov_raw = call_provider(
                primary_prov,
                self._config.llm.model,
                SYSTEM_INSTRUCTION,
                prov_prompt,
                temperature=self._config.conversation.temperature if self._config.conversation.enabled else 0.0,
                timeout_s=float(self._config.llm.timeout_s),
                base_url=self._config.llm.base_url,
            )
            if prov_raw:
                response, parse_reason = self._parse_raw_response(prov_raw, text, social)
                if parse_reason is None:
                    self.usage.record_gemini(
                        feature="chat",
                        action="respond",
                        model=self._config.llm.model or primary_prov,
                        key_label=primary_prov,
                        status="ok",
                        latency_ms=int((time.monotonic() - t0) * 1000),
                    )
                    return BrainResponse(
                        action=response.action,
                        argument=response.argument,
                        reply=response.reply,
                        emotion=response.emotion,
                        keep_listening=response.keep_listening,
                        clarifying_needed=response.clarifying_needed,
                        thought=response.thought,
                        memory_note=response.memory_note,
                        micro_detail=response.micro_detail,
                        user_name=response.user_name,
                        person_note=response.person_note,
                        pattern_note=response.pattern_note,
                        open_loop=response.open_loop,
                        resolved_loop=response.resolved_loop,
                        raw=response.raw,
                        source=primary_prov,
                        extra_actions=response.extra_actions,
                    ), None

        last_reason = "no key"
        if primary_prov != "gemini" and image_bytes is None:
            last_reason = "primary provider unavailable"
        elif self._key_pool.count == 0:
            client = self._ensure_client()
            if client is not None:
                primary_model = models_to_try[0] if models_to_try else self._config.llm.model
                try:
                    raw = self._request(client, text, social, model=primary_model)
                    response, parse_reason = self._parse_raw_response(raw, text, social)
                    if parse_reason is None:
                        response = self._maybe_regenerate_unique(client, text, social, primary_model, response)
                        return response, None
                    last_reason = parse_reason
                except Exception as exc:
                    last_reason = _failure_reason(exc)
        else:
            last_reason = "429"
            for model in models_to_try:
                for key_num, api_key in self._key_pool.candidates(model):
                    key_label = format_key_label(key_num, api_key)
                    self._turn_opts.key_label = key_label
                    try:
                        client = self._client_for_key(api_key)
                        raw = self._request(client, text, social, model=model)
                    except Exception as exc:
                        last_reason = self._key_pool.mark_failure(key_num, exc, model)
                        self.usage.record_gemini(
                            feature="vision" if image_bytes else "chat",
                            action="respond",
                            model=model,
                            key_label=key_label,
                            status=last_reason,
                        )
                        continue

                    response, parse_reason = self._parse_raw_response(raw, text, social)
                    if parse_reason is None:
                        self._key_pool.mark_success(key_num, model)
                        response = self._maybe_regenerate_unique(client, text, social, model, response)
                        return response, None
                    last_reason = parse_reason

        input_mode = getattr(self._turn_opts, "input_mode", "voice")
        if image_bytes is not None:
            return BrainResponse(action="chat", argument="", source="capability",
                                 reply="I couldn't analyze the image."), last_reason
        fallback_prompt = self._build_prompt_text(text, social, input_mode, record_correction=False)
        for prov in self._config.llm.fallback_providers:
            if prov == "gemini" or prov == primary_prov:
                continue
            prov_raw = call_provider(
                prov,
                DEFAULT_MODELS.get(prov, ""),
                SYSTEM_INSTRUCTION,
                fallback_prompt,
                temperature=self._config.conversation.temperature if self._config.conversation.enabled else 0.0,
                timeout_s=float(self._config.llm.timeout_s),
                base_url=self._config.llm.base_url if prov == self._config.llm.provider else "",
            )
            if prov_raw:
                response, parse_reason = self._parse_raw_response(prov_raw, text, social)
                if parse_reason is None:
                    return BrainResponse(
                        action=response.action,
                        argument=response.argument,
                        reply=response.reply,
                        emotion=response.emotion,
                        keep_listening=response.keep_listening,
                        clarifying_needed=response.clarifying_needed,
                        thought=response.thought,
                        memory_note=response.memory_note,
                        micro_detail=response.micro_detail,
                        user_name=response.user_name,
                        person_note=response.person_note,
                        pattern_note=response.pattern_note,
                        open_loop=response.open_loop,
                        resolved_loop=response.resolved_loop,
                        raw=response.raw,
                        source=prov,
                        extra_actions=response.extra_actions,
                    ), None

        return self._offline_fallback(text, social), last_reason

    def _maybe_regenerate_unique(
        self,
        client,
        text: str,
        social: SocialRead,
        model: str,
        response: BrainResponse,
    ) -> BrainResponse:
        """Regenerate once if a chat reply has high n-gram or opening overlap with recent replies."""
        if response.action != "chat" or not response.reply:
            return response
        with self._lock:
            recent = list(self._recent_replies)
        if not has_high_ngram_overlap(response.reply, recent):
            return response
        log.info("Anti-repetition triggered; regenerating reply with fresh phrasing")
        self._turn_opts.avoid_repeat = response.reply
        try:
            retry_raw = self._request(client, text, social, model=model)
            retry_resp, parse_err = self._parse_raw_response(retry_raw, text, social)
            if parse_err is None and retry_resp.reply:
                return retry_resp
        except Exception as exc:
            log.debug("Anti-repetition regeneration skipped: %s", exc)
        finally:
            self._turn_opts.avoid_repeat = ""
        return response

    def _parse_raw_response(
        self, raw: str, text: str, social: SocialRead
    ) -> tuple[BrainResponse, str | None]:
        if not (raw or "").strip():
            log.warning("Gemini returned an empty response")
            return self._offline_fallback(text, social), "invalid json"

        response = self._to_response(raw, text)
        if response.source in {"invalid-json", "bad-action", "bad-target", "empty-target"}:
            return self._offline_fallback(text, social), "invalid json"
        return response, None

    def _log_choice(self, text: str, reason: str | None, source: str) -> None:
        shown = repr(text) if self._config.stt.log_transcripts else f"({len(text.split())} words)"
        if reason:
            log.info("brain=fallback reason=%s input=%s", reason, shown)
        else:
            log.info("brain=%s input=%s", source, shown)

    def _request(self, client, text: str, social: SocialRead, model: str | None = None) -> str:
        attempts = (1,) if self._key_pool.count > 1 else (1, 2)
        last_error: Exception | None = None
        for attempt in attempts:
            try:
                return self._request_once(client, text, social, model=model)
            except TimeoutError as exc:
                last_error = exc
                log.warning("Gemini timed out (attempt %s of %s)", attempt, len(attempts))
        assert last_error is not None
        raise last_error

    def _build_prompt_text(
        self,
        text: str,
        social: SocialRead,
        input_mode: str = "voice",
        *,
        record_correction: bool = True,
    ) -> str:
        sections: list[str] = [
            self._mind_line(),
            f"[SOCIAL & EMOTIONAL READ]\n{social.prompt_hint}",
        ]
        lowered = (text or "").lower()
        if any(phrase in lowered for phrase in _CORRECTION_PHRASES):
            sections.append(
                "[USER CORRECTION: The user disliked or rejected your previous answer. "
                "Drop the old angle completely, adapt to their feedback, and give a fresh, natural human response.]"
            )
        summaries = self.history_db.recent_summaries(limit=3)
        if summaries:
            sum_lines = [f"- ({humanize_ago(s.created_at) or s.created_at}): {s.summary}" for s in summaries]
            sections.append("[PAST SESSION SUMMARIES]\n" + "\n".join(sum_lines))
        context_block = self.memory.format_context()
        if context_block:
            sections.append(context_block)
        with self._lock:
            recent_lines = [r[:120] for r in self._recent_replies]
        if recent_lines:
            sections.append(
                "[RECENT REPLIES — DO NOT REUSE OPENINGS, PHRASES, OR SENTENCE STRUCTURE]\n"
                + "\n".join(f"- {line}" for line in recent_lines)
            )
        avoid_repeat = getattr(self._turn_opts, "avoid_repeat", "")
        if avoid_repeat:
            sections.append(
                f"[ANTI-REPETITION RETRY: Your previous draft ({avoid_repeat!r}) overlapped too much with a recent reply. "
                "Write a completely different opening, phrasing, and sentence structure.]"
            )
        now_str = datetime.now().strftime("%H:%M")
        if input_mode == "voice":
            sections.append(
                f"[VOICE ANCHOR | {now_str}] Input is from speech (handle minor ASR typos gracefully). "
                "Keep reply short for voice: 1 to 3 natural spoken sentences unless the user asks for detail. "
                "No markdown/bullets/emojis, spell out symbols."
            )
        else:
            sections.append(f"[TEXT MODE | {now_str}] User typed in chat; concise natural phrasing.")
        sections.append(f"User now says: {text}")
        return "\n\n".join(sections)

    def _request_once(
        self,
        client,
        text: str,
        social: SocialRead,
        model: str | None = None,
        *,
        key_label: str = "",
        image_bytes: bytes | None = None,
    ) -> str:
        from google.genai import types

        input_mode = getattr(self._turn_opts, "input_mode", "voice")
        if image_bytes is None:
            image_bytes = getattr(self._turn_opts, "image_bytes", None)
        if not key_label:
            key_label = getattr(self._turn_opts, "key_label", "")
        deadline_ms = max(self._config.llm.timeout_ms, GEMINI_MIN_DEADLINE_MS)
        wait_s = max(0.1, self._config.llm.timeout_s)
        outcome: dict = {}
        active_model = model or self._config.llm.model

        prompt_text = self._build_prompt_text(text, social, input_mode, record_correction=True)
        contents: object = prompt_text
        if image_bytes:
            contents = [
                prompt_text,
                types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
            ]

        def work() -> None:
            try:
                outcome["text"] = self._call_model(
                    client,
                    contents,
                    types,
                    deadline_ms,
                    model=active_model,
                    key_label=key_label,
                    is_vision=bool(image_bytes),
                )
            except Exception as exc:
                outcome["error"] = exc

        worker = threading.Thread(target=work, name="joe-gemini", daemon=True)
        worker.start()
        worker.join(wait_s)
        if worker.is_alive():
            raise TimeoutError(f"Gemini timed out after {wait_s:.0f}s")
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("text") or ""

    def _call_model(
        self,
        client,
        contents: object,
        types,
        deadline_ms: int,
        model: str | None = None,
        *,
        key_label: str = "",
        is_vision: bool = False,
    ) -> str:
        temperature = (
            self._config.conversation.temperature
            if self._config.conversation.enabled
            else 0.0
        )
        active_model = model or self._config.llm.model
        cfg_kwargs: dict = {
            "system_instruction": SYSTEM_INSTRUCTION,
            "response_mime_type": "application/json",
            "temperature": temperature,
            "max_output_tokens": 2048,
            "http_options": types.HttpOptions(timeout=deadline_ms),
        }
        if hasattr(types, "AutomaticFunctionCallingConfig"):
            cfg_kwargs["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(disable=True)
        if hasattr(types, "ThinkingConfig") and any(
            tag in active_model for tag in ("2.5", "3.", "3-", "4-")
        ):
            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)

        t0 = time.monotonic()
        try:
            response = client.models.generate_content(
                model=active_model,
                contents=contents,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
        except Exception as exc:
            if "thinking" in str(exc).lower() and "thinking_config" in cfg_kwargs:
                cfg_kwargs.pop("thinking_config", None)
                response = client.models.generate_content(
                    model=active_model,
                    contents=contents,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
            else:
                raise
        latency_ms = int((time.monotonic() - t0) * 1000)
        feat = "vision" if is_vision else "chat"
        self.usage.record_gemini(
            feature=feat,
            action="respond",
            model=active_model,
            key_label=key_label,
            status="ok",
            latency_ms=latency_ms,
            response=response,
        )
        try:
            text_out = response.text
        except Exception as exc:
            raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc
        return text_out or ""

    def _to_response(self, raw: str, text: str) -> BrainResponse:
        data = decode_model_json(raw)
        if data is None:
            log.warning("Unusable model response")
            return self._unknown(text, "invalid-json")

        action = data.get("action")
        target = data.get("target", "")
        reply = data.get("reply", "")
        emotion = str(data.get("emotion", "warm") or "warm").strip().lower()
        if emotion not in VALID_EMOTIONS:
            emotion = "warm"
        clarifying_needed = bool(data.get("clarifying_needed", False))
        keep_listening = bool(data.get("keep_listening", action == "chat")) or clarifying_needed

        valid_actions = (*ALLOWED_ACTIONS, "chat", "sleep", UNKNOWN)
        if not isinstance(action, str) or action not in valid_actions:
            log.warning("Gemini returned an unusable action %r", action)
            return self._unknown(text, "bad-action")
        if not isinstance(target, str):
            log.warning("Model returned a non-string target")
            return self._unknown(text, "bad-target")

        target = target.strip()
        raw_reply = str(reply).strip() if isinstance(reply, str) else ""
        reply, thought = extract_think(raw_reply)
        if not thought:
            thought = _clean_str(data.get("thought"))

        if action == UNKNOWN:
            return BrainResponse(
                action=UNKNOWN,
                argument="",
                reply=reply or "Say that again for me? I want to make sure I heard you right.",
                emotion="attentive",
                keep_listening=self._config.conversation.stay_listening_after_chat,
                raw=text,
                source="model-said-unknown",
            )

        arg_required_actions = {
            "open_app",
            "play_song",
            "play_video",
            "search_web",
            "browser_open",
            "browser_automate",
            "find_files",
            "read_file",
            "rename_file",
            "delete_file",
            "read_metadata",
            "delete_metadata",
            "create_folder",
            "remove_background",
            "convert_file",
            "copy_text",
        }
        if action in arg_required_actions and not target:
            log.warning("Gemini returned %s with an empty target", action)
            return self._unknown(text, "empty-target")

        allow_empty_reply = bool(getattr(self._turn_opts, "allow_empty_reply", False))
        if action == "chat" and not reply and not allow_empty_reply:
            reply = "I'm right here with you. Tell me what's actually going on."
        if action == "sleep":
            keep_listening = False
            if not reply:
                reply = "Goodnight. I'll be right here whenever you look for me."

        raw_extra = data.get("actions")
        extra_actions: list[tuple[str, str]] = []
        if isinstance(raw_extra, list):
            for item in raw_extra:
                if isinstance(item, dict):
                    ex_act = item.get("action")
                    ex_tgt = item.get("target", "")
                    if isinstance(ex_act, str) and ex_act in ALLOWED_ACTIONS and isinstance(ex_tgt, str):
                        ex_clean = ex_tgt.strip()
                        if ex_act in arg_required_actions and not ex_clean:
                            continue
                        extra_actions.append((ex_act, ex_clean))

        if action == "chat" and extra_actions:
            action, target = extra_actions.pop(0)

        if action == "chat" and not self._config.conversation.stay_listening_after_chat:
            keep_listening = False

        return BrainResponse(
            action=action,
            argument=target,
            reply=reply,
            emotion=emotion,
            keep_listening=keep_listening,
            clarifying_needed=clarifying_needed,
            thought=thought,
            memory_note=_clean_str(data.get("memory_note")),
            micro_detail=_clean_str(data.get("micro_detail")),
            user_name=_clean_str(data.get("user_name")),
            person_note=_clean_str(data.get("person_note")),
            pattern_note=_clean_str(data.get("pattern_note")),
            open_loop=_clean_str(data.get("open_loop")),
            resolved_loop=_clean_str(data.get("resolved_loop")),
            raw=text,
            source="gemini",
            extra_actions=tuple(extra_actions),
        )

    def _pick_offline_reply(self, candidates: tuple[str, ...] | list[str]) -> str:
        """Choose a human-sounding fallback line without repeating recent ones."""
        with self._lock:
            fresh = [c for c in candidates if c not in self._recent_offline_replies]
            pool = fresh or [c for c in candidates if not self._recent_offline_replies or c != self._recent_offline_replies[-1]] or list(candidates)
            choice = random.choice(pool)
            self._recent_offline_replies.append(choice)
            return choice

    def _offline_fallback(self, text: str, social: SocialRead) -> BrainResponse:
        command = keyword_parse(text)
        if command is not None:
            reply = _offline_reply_for_action(command)
            emotion = "warm" if command.action != "sleep" else "reflective"
            return BrainResponse(
                action=command.action,
                argument=command.argument,
                reply=reply,
                emotion=emotion,
                keep_listening=False,
                raw=command.raw,
                source="keyword-fallback",
            )

        lowered = normalise(text)
        raw_lower = (text or "").strip().lower()
        if self._config.conversation.enabled and lowered:
            if any(phrase in raw_lower for phrase in ("hear me", "can you hear", "how can you hear", "are you listening")):
                return BrainResponse(
                    action="chat",
                    argument="",
                    reply=self._pick_offline_reply(_HEARING_REPLIES),
                    emotion="attentive",
                    keep_listening=self._config.conversation.stay_listening_after_chat,
                    raw=text,
                    source="offline-chat",
                )

            if social.deflection or social.energy_drop:
                pool = _LATE_NIGHT_DEFLECTION_REPLIES if social.time_context == "late_night" else _DEFLECTION_REPLIES
                return BrainResponse(
                    action="chat",
                    argument="",
                    reply=self._pick_offline_reply(pool),
                    emotion="guarded_deflection",
                    keep_listening=self._config.conversation.stay_listening_after_chat,
                    raw=text,
                    source="offline-chat",
                )

            for trigger, (emotion, candidates) in EMOTIONAL_KEYWORDS.items():
                if re.search(rf"\b{re.escape(trigger)}\b", lowered):
                    return BrainResponse(
                        action="chat",
                        argument="",
                        reply=self._pick_offline_reply(candidates),
                        emotion=emotion,
                        keep_listening=self._config.conversation.stay_listening_after_chat,
                        raw=text,
                        source="offline-chat",
                    )

            is_question = "?" in (text or "") or lowered.split()[0] in {
                "how",
                "why",
                "what",
                "who",
                "when",
                "where",
                "do",
                "are",
                "can",
                "could",
                "would",
                "will",
                "is",
            }
            if is_question:
                return BrainResponse(
                    action="chat",
                    argument="",
                    reply=self._pick_offline_reply(_QUESTION_REPLIES),
                    emotion="attentive",
                    keep_listening=self._config.conversation.stay_listening_after_chat,
                    raw=text,
                    source="offline-chat",
                )

            if len(lowered.split()) >= 3:
                return BrainResponse(
                    action="chat",
                    argument="",
                    reply=self._pick_offline_reply(_GENERAL_CHAT_REPLIES),
                    emotion="warm",
                    keep_listening=self._config.conversation.stay_listening_after_chat,
                    raw=text,
                    source="offline-chat",
                )

        return self._unknown(text, "keyword-no-match")

    @staticmethod
    def _unknown(text: str, reason: str) -> BrainResponse:
        log.info("Command %s is unknown (%s)", _shown(text), reason)
        return BrainResponse(
            action=UNKNOWN,
            argument="",
            reply="Say that again for me?",
            emotion="attentive",
            keep_listening=False,
            raw=text,
            source=reason,
        )


def _clean_str(value: object) -> str:
    return str(value).strip() if isinstance(value, str) else ""


def _offline_reply_for_action(command: ParsedCommand) -> str:
    if command.action == "open_app":
        app_name = command.argument.title()
        return random.choice((
            f"On it—opening {app_name}.",
            f"Sure, pulling up {app_name} for you.",
            f"Opening {app_name} now.",
        ))
    if command.action in {"play_song", "play_video"}:
        return random.choice((
            f"Putting on {command.argument} for you.",
            f"Playing {command.argument} now.",
        ))
    if command.action == "search_web":
        return f"Looking up {command.argument} for you."
    if command.action == "find_files":
        return f"Checking your folders for {command.argument}."
    if command.action == "organize_files":
        folder = command.argument or "downloads"
        return f"Let me sort through {folder} and show you a clean layout."
    if command.action == "undo_organize":
        return "Putting those files back where they were."
    if command.action == "open_folder":
        return f"Opening {command.argument} folder."
    if command.action == "take_screenshot":
        return "Captured your screen and copied it to clipboard."
    if command.action == "open_vscode":
        return f"Opening {command.argument or 'VS Code'} in VS Code."
    if command.action == "open_terminal":
        return f"Opening terminal{f' in {command.argument}' if command.argument else ''}."
    if command.action == "system_status":
        return "Checking your system status."
    if command.action == "sleep":
        return "Goodnight. I'll be right here whenever you look for me."
    return ""


LlmParser = JoeBrain
