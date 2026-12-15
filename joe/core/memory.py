"""Structured relationship, open-loop, and conversational memory for Joe."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

MAX_PERSISTED_FACTS = 30
MAX_MICRO_DETAILS = 25
MAX_MOOD_NOTES = 15
MAX_PEOPLE = 20
MAX_PATTERNS = 15
MAX_OPEN_LOOPS = 10


class MemoryStore:
    """Thread-safe rolling turns + persisted relationship & emotional memory."""

    def __init__(self, path: Path, max_turns: int = 20) -> None:
        self._path = path
        self._max_turns = max(1, max_turns)
        self._lock = threading.Lock()
        self._history: deque[dict[str, str]] = deque(maxlen=self._max_turns * 2)
        self._user_word_counts: deque[int] = deque(maxlen=8)
        self._user_name: str = ""
        self._profile: dict[str, str] = {}
        self._onboarded: bool = False
        self._facts: list[str] = []
        self._micro_details: list[str] = []
        self._people: dict[str, str] = {}
        self._patterns: list[str] = []
        self._open_loops: list[str] = []
        self._moods: list[dict[str, str]] = []
        self._rapport_level: int = 0
        self._interrupted_last_turn: bool = False
        self._interrupted_heard: str = ""
        self._load()

    def _load(self) -> None:
        try:
            if not self._path.is_file():
                return
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            self._user_name = str(data.get("user_name", "") or "").strip()
            self._onboarded = bool(data.get("onboarded", False))
            raw_profile = data.get("profile") or {}
            if isinstance(raw_profile, dict):
                self._profile = {
                    str(k).strip(): str(v).strip()
                    for k, v in raw_profile.items()
                    if str(k).strip() and str(v).strip()
                }
            try:
                self._rapport_level = int(data.get("rapport_level", 0) or 0)
            except (TypeError, ValueError):
                self._rapport_level = 0

            raw_facts = data.get("facts") or []
            if isinstance(raw_facts, list):
                self._facts = [str(f).strip() for f in raw_facts if str(f).strip()][-MAX_PERSISTED_FACTS:]

            raw_micro = data.get("micro_details") or []
            if isinstance(raw_micro, list):
                self._micro_details = [str(m).strip() for m in raw_micro if str(m).strip()][-MAX_MICRO_DETAILS:]

            raw_history = data.get("history") or []
            if isinstance(raw_history, list):
                for entry in raw_history[-(self._max_turns * 2) :]:
                    if isinstance(entry, dict) and entry.get("role") and entry.get("text"):
                        role = str(entry["role"]).strip()
                        txt = str(entry["text"]).strip()
                        self._history.append({"role": role, "text": txt})
                        if role == "user":
                            self._user_word_counts.append(len(txt.split()))

            raw_people = data.get("people") or {}
            if isinstance(raw_people, dict):
                self._people = {
                    str(k).strip(): str(v).strip()
                    for k, v in list(raw_people.items())[-MAX_PEOPLE:]
                    if str(k).strip() and str(v).strip()
                }

            raw_patterns = data.get("patterns") or []
            if isinstance(raw_patterns, list):
                self._patterns = [str(p).strip() for p in raw_patterns if str(p).strip()][-MAX_PATTERNS:]

            raw_loops = data.get("open_loops") or []
            if isinstance(raw_loops, list):
                self._open_loops = [str(item).strip() for item in raw_loops if str(item).strip()][-MAX_OPEN_LOOPS:]

            raw_moods = data.get("moods") or []
            if isinstance(raw_moods, list):
                self._moods = [
                    {"time": str(m.get("time", "")), "emotion": str(m.get("emotion", ""))}
                    for m in raw_moods
                    if isinstance(m, dict) and m.get("emotion")
                ][-MAX_MOOD_NOTES:]
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            log.exception("Could not read memory file %s", self._path)

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "user_name": self._user_name,
                "onboarded": self._onboarded,
                "profile": self._profile,
                "rapport_level": self._rapport_level,
                "facts": self._facts,
                "micro_details": self._micro_details,
                "people": self._people,
                "patterns": self._patterns,
                "open_loops": self._open_loops,
                "moods": self._moods,
                "history": list(self._history),
            }
            tmp_path = self._path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            import os

            os.replace(tmp_path, self._path)
        except OSError:
            log.exception("Could not save memory file %s", self._path)

    def add_turn(self, role: str, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        with self._lock:
            self._history.append({"role": role, "text": cleaned})
            if role == "user":
                self._user_word_counts.append(len(cleaned.split()))
            self._save()

    def mark_interrupted(self, heard_text: str = "") -> None:
        """Note that the user interrupted Joe mid-speech on the previous turn."""
        with self._lock:
            self._interrupted_last_turn = True
            self._interrupted_heard = (heard_text or "").strip()

    def consume_interrupted(self) -> bool:
        """Return True once if the user interrupted Joe's last spoken reply."""
        with self._lock:
            was = self._interrupted_last_turn
            self._interrupted_last_turn = False
            self._interrupted_heard = ""
            return was

    def recent_user_word_counts(self) -> list[int]:
        with self._lock:
            return list(self._user_word_counts)

    def remember(
        self,
        note: str = "",
        emotion: str = "",
        *,
        user_name: str = "",
        person_note: str = "",
        pattern_note: str = "",
        micro_detail: str = "",
        open_loop: str = "",
        resolved_loop: str = "",
        bump_rapport: bool = False,
    ) -> None:
        changed = False
        with self._lock:
            name_clean = " ".join((user_name or "").split()).strip()
            if name_clean and name_clean != self._user_name:
                self._user_name = name_clean
                changed = True

            note_clean = " ".join((note or "").split()).strip()
            if note_clean and note_clean not in self._facts:
                self._facts.append(note_clean)
                self._facts = self._facts[-MAX_PERSISTED_FACTS:]
                changed = True

            if person_note and ":" in person_note:
                person, _, rel = person_note.partition(":")
                p_clean = person.strip()
                r_clean = rel.strip()
                if p_clean and r_clean:
                    self._people[p_clean] = r_clean
                    if len(self._people) > MAX_PEOPLE:
                        oldest = next(iter(self._people))
                        self._people.pop(oldest, None)
                    changed = True

            pat_clean = " ".join((pattern_note or "").split()).strip()
            if bump_rapport and pat_clean and pat_clean not in self._patterns:
                self._patterns.append(pat_clean)
                self._patterns = self._patterns[-MAX_PATTERNS:]
                changed = True

            micro_clean = " ".join((micro_detail or "").split()).strip()
            if micro_clean and micro_clean not in self._micro_details:
                self._micro_details.append(micro_clean)
                self._micro_details = self._micro_details[-MAX_MICRO_DETAILS:]
                changed = True

            loop_clean = " ".join((open_loop or "").split()).strip()
            if bump_rapport and loop_clean and loop_clean not in self._open_loops:
                self._open_loops.append(loop_clean)
                self._open_loops = self._open_loops[-MAX_OPEN_LOOPS:]
                changed = True

            res_clean = " ".join((resolved_loop or "").split()).strip().lower()
            if res_clean:
                kept = [
                    item
                    for item in self._open_loops
                    if res_clean not in item.lower() and item.lower() not in res_clean
                ]
                if len(kept) != len(self._open_loops):
                    self._open_loops = kept
                    changed = True

            emo_clean = (emotion or "").strip().lower()
            if emo_clean and emo_clean not in {"warm", "attentive"}:
                self._moods.append({
                    "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "emotion": emo_clean,
                })
                self._moods = self._moods[-MAX_MOOD_NOTES:]
                changed = True

            if bump_rapport:
                self._rapport_level += 1
                changed = True

            if changed:
                self._save()

    def recent_turns(self) -> list[dict[str, str]]:
        with self._lock:
            return list(self._history)

    def facts(self) -> list[str]:
        with self._lock:
            return list(self._facts)

    def open_loops(self) -> list[str]:
        with self._lock:
            return list(self._open_loops)

    def people(self) -> dict[str, str]:
        with self._lock:
            return dict(self._people)

    def patterns(self) -> list[str]:
        with self._lock:
            return list(self._patterns)

    def micro_details(self) -> list[str]:
        with self._lock:
            return list(self._micro_details)

    def moods(self) -> list[dict[str, str]]:
        with self._lock:
            return [dict(m) for m in self._moods]

    def rapport_level(self) -> int:
        with self._lock:
            return self._rapport_level

    def user_name(self) -> str:
        with self._lock:
            return self._user_name

    def is_onboarded(self) -> bool:
        with self._lock:
            return self._onboarded

    def profile(self) -> dict[str, str]:
        with self._lock:
            return dict(self._profile)

    def set_profile(
        self,
        *,
        name: str = "",
        age: str = "",
        country: str = "",
        location: str = "",
        parents: str = "",
        interests: str = "",
        onboarded: bool = True,
    ) -> None:
        with self._lock:
            if name.strip():
                self._user_name = name.strip()
                self._profile["name"] = name.strip()
            for key, val in (
                ("age", age),
                ("country", country),
                ("location", location),
                ("parents", parents),
                ("interests", interests),
            ):
                clean = " ".join((val or "").split()).strip()
                if clean:
                    self._profile[key] = clean
            self._onboarded = onboarded
            self._save()

    def format_context(self) -> str:
        """Render structured relationship memory & recent dialogue for JoeBrain."""
        with self._lock:
            parts: list[str] = []
            if self._user_name:
                parts.append(f"User's name: {self._user_name}")
            if self._profile:
                prof_lines = [f"{k}: {v}" for k, v in self._profile.items() if k != "name"]
                if prof_lines:
                    parts.append("User profile (use naturally when relevant): " + " | ".join(prof_lines))
            if self._rapport_level > 0:
                familiarity = "new" if self._rapport_level < 5 else "familiar" if self._rapport_level < 20 else "deeply close"
                parts.append(f"Rapport depth: {familiarity} ({self._rapport_level} meaningful turns)")
            if self._facts:
                parts.append("Known about them:\n" + "\n".join(f"- {f}" for f in self._facts[-6:]))
            if self._micro_details:
                parts.append(
                    "Subtle details (use only when naturally relevant):\n"
                    + "\n".join(f"- {m}" for m in self._micro_details[-4:])
                )
            if self._people:
                parts.append(
                    "People in their life:\n"
                    + "\n".join(f"- {k}: {v}" for k, v in list(self._people.items())[-6:])
                )
            if self._patterns:
                parts.append("Observed patterns:\n" + "\n".join(f"- {p}" for p in self._patterns[-3:]))
            if self._open_loops:
                parts.append("Open threads:\n" + "\n".join(f"- {o}" for o in self._open_loops[-3:]))
            if self._moods:
                last_mood = self._moods[-1]
                parts.append(f"Recent emotional baseline: {last_mood['emotion']} ({last_mood['time']})")
            if self._history:
                turns = "\n".join(
                    f"{entry['role'].capitalize()}: {entry['text']}"
                    for entry in list(self._history)[-12:]
                )
                parts.append(f"Current conversation:\n{turns}")
            if self._interrupted_last_turn:
                if self._interrupted_heard:
                    parts.append(
                        f'[CONVERSATION CUE: The user interrupted you mid-sentence after hearing: '
                        f'"{self._interrupted_heard}..." — acknowledge or pivot naturally without repeating.]'
                    )
                else:
                    parts.append(
                        "[CONVERSATION CUE: The user just interrupted you mid-sentence. "
                        "Acknowledge or pivot naturally like a human—do not repeat what you were saying.]"
                    )
            return "\n\n".join(parts)

    def add_fact(self, text: str) -> bool:
        clean = " ".join((text or "").split()).strip()
        if not clean:
            return False
        with self._lock:
            if clean in self._facts:
                return False
            self._facts.append(clean)
            self._facts = self._facts[-MAX_PERSISTED_FACTS:]
            self._save()
            return True

    def update_fact(self, index: int, new_text: str) -> bool:
        clean = " ".join((new_text or "").split()).strip()
        if not clean:
            return False
        with self._lock:
            if 0 <= index < len(self._facts):
                self._facts[index] = clean
                self._save()
                return True
        return False

    def delete_fact(self, index: int) -> bool:
        with self._lock:
            if 0 <= index < len(self._facts):
                self._facts.pop(index)
                self._save()
                return True
        return False

    def delete_person(self, name: str) -> bool:
        with self._lock:
            if name in self._people:
                self._people.pop(name, None)
                self._save()
                return True
        return False

    def delete_open_loop(self, index: int) -> bool:
        with self._lock:
            if 0 <= index < len(self._open_loops):
                self._open_loops.pop(index)
                self._save()
                return True
        return False

    def update_open_loop(self, index: int, new_text: str) -> bool:
        clean = " ".join((new_text or "").split()).strip()
        if not clean:
            return False
        with self._lock:
            if 0 <= index < len(self._open_loops):
                self._open_loops[index] = clean
                self._save()
                return True
        return False

    def update_micro_detail(self, index: int, new_text: str) -> bool:
        clean = " ".join((new_text or "").split()).strip()
        if not clean:
            return False
        with self._lock:
            if 0 <= index < len(self._micro_details):
                self._micro_details[index] = clean
                self._save()
                return True
        return False

    def delete_micro_detail(self, index: int) -> bool:
        with self._lock:
            if 0 <= index < len(self._micro_details):
                self._micro_details.pop(index)
                self._save()
                return True
        return False

    def update_person(self, name: str, relation: str) -> bool:
        n_clean = " ".join((name or "").split()).strip()
        r_clean = " ".join((relation or "").split()).strip()
        if not n_clean or not r_clean:
            return False
        with self._lock:
            self._people[n_clean] = r_clean
            while len(self._people) > MAX_PEOPLE:
                oldest = next(iter(self._people))
                self._people.pop(oldest, None)
            self._save()
            return True

    def update_pattern(self, index: int, new_text: str) -> bool:
        clean = " ".join((new_text or "").split()).strip()
        if not clean:
            return False
        with self._lock:
            if 0 <= index < len(self._patterns):
                self._patterns[index] = clean
                self._save()
                return True
        return False

    def delete_pattern(self, index: int) -> bool:
        with self._lock:
            if 0 <= index < len(self._patterns):
                self._patterns.pop(index)
                self._save()
                return True
        return False

    def delete_mood(self, index: int) -> bool:
        with self._lock:
            if 0 <= index < len(self._moods):
                self._moods.pop(index)
                self._save()
                return True
        return False

    def clear(self) -> None:
        with self._lock:
            self._history.clear()
            self._user_word_counts.clear()
            self._user_name = ""
            self._profile.clear()
            self._onboarded = False
            self._facts.clear()
            self._micro_details.clear()
            self._people.clear()
            self._patterns.clear()
            self._open_loops.clear()
            self._moods.clear()
            self._rapport_level = 0
            self._interrupted_last_turn = False
            self._interrupted_heard = ""
            # Remove the file entirely; a new one will be created on the next remember() call.
            try:
                if self._path.exists():
                    self._path.unlink()
            except OSError:
                log.warning(
                    "Could not remove memory file %s — clearing in-memory state only", self._path
                )
