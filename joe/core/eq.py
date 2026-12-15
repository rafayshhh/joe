"""Real-time social and emotional subtext analyzer for Joe."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

_DEFLECTION_PHRASES = (
    "i'm fine",
    "im fine",
    "i am fine",
    "just tired",
    "nothing much",
    "not much",
    "it is what it is",
    "it's whatever",
    "whatever",
    "doesn't matter",
    "doesnt matter",
    "forget it",
    "never mind",
    "nevermind",
    "no worries",
    "i guess",
    "all good",
    "kuch nahi",
    "theek hoon",
    "bas thak gaya",
    "bas thak gayi",
    "chhoro",
)

_CURT_TOKENS = {"fine", "ok", "okay", "nothing", "idk", "nm", "k", "meh", "nah"}

_COMMAND_HINT_WORDS = {
    "open",
    "launch",
    "start",
    "run",
    "show",
    "read",
    "strip",
    "delete",
    "remove",
    "convert",
    "rename",
    "organize",
    "arrange",
    "sort",
    "find",
    "search",
    "play",
    "chalao",
    "kholo",
    "lagao",
    "karo",
    "metadata",
    "folder",
    "file",
    "desktop",
    "downloads",
    "documents",
    "screenshot",
    "clipboard",
    "specs",
    "status",
    "listen",
    "ops",
    "oops",
    "png",
    "jpg",
    "pdf",
    "spotify",
    "chrome",
    "cursor",
    "vscode",
    "python",
    "code",
    "coding",
    "bug",
    "error",
    "debug",
    "script",
    "function",
    "class",
    "test",
    "tests",
    "git",
    "sql",
    "api",
    "server",
    "build",
    "refactor",
    "project",
}

_LONELY_WORDS = {"lonely", "alone", "empty", "invisible", "nobody", "no one", "akela", "akeli"}
_BURNOUT_WORDS = {"tired", "exhausted", "drained", "burned out", "burnt out", "overwhelmed", "sleepy"}
_ANXIOUS_WORDS = {"anxious", "scared", "worried", "panic", "overthinking", "nervous", "stressed"}
_HURT_WORDS = {"sad", "hurt", "broken", "cry", "crying", "miss", "regret", "guilty", "disappointed"}
_WARM_WORDS = {"happy", "excited", "proud", "relieved", "good news", "won", "nailed", "love"}
_HEDGES = re.compile(r"\b(maybe|i guess|kind of|kinda|sort of|probably|just)\b", re.IGNORECASE)


@dataclass(frozen=True)
class SocialRead:
    """Behavioral and emotional cues extracted from one user message."""

    time_context: str
    hour: int
    deflection: bool
    energy_drop: bool
    subtext_cue: str
    word_count: int
    prompt_hint: str


def time_bucket(hour: int) -> str:
    if hour >= 23 or hour < 5:
        return "late_night"
    if 5 <= hour < 9:
        return "early_morning"
    if 9 <= hour < 17:
        return "daytime"
    return "evening"


class SocialSignalAnalyzer:
    """Reads unspoken social cues (deflections, energy drops, time context)."""

    def analyze(
        self,
        text: str,
        recent_word_counts: Sequence[int] = (),
        *,
        now: datetime | None = None,
    ) -> SocialRead:
        current = now or datetime.now()
        hour = current.hour
        bucket = time_bucket(hour)

        raw = (text or "").strip()
        lowered = raw.lower()
        words = re.findall(r"[\w']+", lowered)
        word_count = len(words)
        token_set = set(words)

        is_command_like = bool(token_set & _COMMAND_HINT_WORDS)

        deflection = (
            not is_command_like
            and (
                lowered in _CURT_TOKENS
                or any(phrase in lowered for phrase in _DEFLECTION_PHRASES)
                or (word_count <= 2 and bool(token_set & _CURT_TOKENS))
            )
        )

        energy_drop = False
        if not is_command_like and len(recent_word_counts) >= 2:
            avg_prev = sum(recent_word_counts[-3:]) / min(3, len(recent_word_counts))
            if avg_prev >= 8 and word_count <= 3 and not is_command_like:
                energy_drop = True

        if token_set & _LONELY_WORDS or "no one" in lowered:
            subtext = "lonely"
        elif deflection or energy_drop:
            subtext = "guarded"
        elif token_set & _BURNOUT_WORDS:
            subtext = "burned_out"
        elif token_set & _ANXIOUS_WORDS:
            subtext = "overthinking"
        elif token_set & _HURT_WORDS:
            subtext = "hurting"
        elif token_set & _WARM_WORDS:
            subtext = "warm_open"
        elif len(_HEDGES.findall(lowered)) >= 2:
            subtext = "hesitant"
        else:
            subtext = "open"

        hints: list[str] = [f"Time: {bucket} ({current.strftime('%H:%M')})"]
        if deflection:
            hints.append(
                "User is deflecting or minimizing ('fine'/'nothing'/'idk') — read past the surface gently; don't interrogate, notice the shield with warmth or light wit."
            )
        if energy_drop:
            hints.append(
                f"Noticeable energy drop ({word_count} words after longer turns) — user may be pulling back or overwhelmed; slow down and stay close."
            )
        if subtext == "hesitant":
            hints.append("Multiple hedges ('maybe'/'i guess') — user is testing whether it's safe to say what they actually feel.")
        if bucket == "late_night":
            hints.append("Late-night quiet hours — keep tone softer, unhurried, and intimate.")

        return SocialRead(
            time_context=bucket,
            hour=hour,
            deflection=deflection,
            energy_drop=energy_drop,
            subtext_cue=subtext,
            word_count=word_count,
            prompt_hint=" | ".join(hints),
        )
