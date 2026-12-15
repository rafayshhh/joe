"""Joe state machine.

SLEEPING -> WAKING -> LISTENING -> WORKING -> SPEAKING -> LISTENING (multi-turn)
                                                    \\-> DONE -> SLEEPING

The machine owns the timers for every timed transition so the UI and audio
layers react cleanly to `state_changed` without blocking the Qt event loop.
"""

from __future__ import annotations

import json
import logging
import time
from enum import Enum, auto
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from joe.core.config import Timeouts

log = logging.getLogger(__name__)

MAX_WAKING_HOLD_MS = 5000
MAX_SPEAKING_HOLD_MS = 25000


class State(Enum):
    SLEEPING = auto()
    WAKING = auto()
    LISTENING = auto()
    WORKING = auto()
    SPEAKING = auto()
    DONE = auto()


SPRITE_FOR_STATE: dict[State, str] = {
    State.SLEEPING: "idle",
    State.WAKING: "lonely_lean",
    State.LISTENING: "listening",
    State.WORKING: "thinking",
    State.SPEAKING: "speaking_closed",
    State.DONE: "warm_smile",
}


def load_pose_mappings(hologram_dir: Path) -> tuple[tuple[str, ...], dict[State, str], dict[str, str]]:
    """Load pose list, state->pose, and emotion->pose mappings from poses.json."""
    default_poses = (
        "idle",
        "listening",
        "speaking_closed",
        "speaking_small",
        "speaking_wide",
        "speaking_o",
        "warm_smile",
        "lonely_lean",
        "reaching",
        "thinking",
        "surprised",
        "blink",
    )
    state_map = dict(SPRITE_FOR_STATE)
    emotion_map: dict[str, str] = {
        "lonely_fix": "reaching",
        "empathetic": "lonely_lean",
        "quiet_comfort": "lonely_lean",
        "guarded_deflection": "listening",
        "playful_tease": "warm_smile",
        "proud_warmth": "warm_smile",
        "warm": "warm_smile",
        "playful": "warm_smile",
        "attentive": "listening",
        "reflective": "lonely_lean",
        "thinking": "thinking",
        "surprised": "surprised",
        "error": "surprised",
    }
    poses_file = hologram_dir / "poses.json"
    if not poses_file.is_file():
        return default_poses, state_map, emotion_map
    try:
        raw = json.loads(poses_file.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default_poses, state_map, emotion_map
        poses_raw = raw.get("poses")
        poses = tuple(str(p) for p in poses_raw if str(p).strip()) if isinstance(poses_raw, list) else default_poses
        states_raw = raw.get("states")
        if isinstance(states_raw, dict):
            for st in State:
                val = states_raw.get(st.name)
                if isinstance(val, str) and val.strip():
                    state_map[st] = val.strip()
        emotions_raw = raw.get("emotions")
        if isinstance(emotions_raw, dict):
            for k, v in emotions_raw.items():
                if isinstance(k, str) and isinstance(v, str) and v.strip():
                    emotion_map[k.strip()] = v.strip()
        return poses or default_poses, state_map, emotion_map
    except Exception:
        log.exception("Failed to parse %s, using default pose mappings", poses_file)
        return default_poses, state_map, emotion_map

ALLOWED_TRANSITIONS: dict[State, frozenset[State]] = {
    State.SLEEPING: frozenset({State.WAKING}),
    State.WAKING: frozenset({State.LISTENING, State.SLEEPING}),
    State.LISTENING: frozenset({State.WORKING, State.SPEAKING, State.SLEEPING}),
    State.WORKING: frozenset({State.SPEAKING, State.DONE, State.SLEEPING}),
    State.SPEAKING: frozenset({State.LISTENING, State.DONE, State.SLEEPING}),
    State.DONE: frozenset({State.SLEEPING}),
}


class StateMachine(QObject):
    """Drives Joe through wake, listening, thinking, speaking, and sleeping."""

    state_changed = pyqtSignal(object)  # State
    command_requested = pyqtSignal(str)  # user utterance or typed input

    def __init__(
        self,
        timeouts: Timeouts,
        parent: QObject | None = None,
        max_waking_hold_ms: int = MAX_WAKING_HOLD_MS,
        max_speaking_hold_ms: int = MAX_SPEAKING_HOLD_MS,
    ) -> None:
        super().__init__(parent)
        self._timeouts = timeouts
        self._max_waking_hold_ms = max_waking_hold_ms
        self._max_speaking_hold_ms = max_speaking_hold_ms
        self._state = State.SLEEPING
        self._waking_started = 0.0
        self._waking_held = False
        self._in_conversation = False
        self._pending_keep_listening = False

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)

    @property
    def state(self) -> State:
        return self._state

    @property
    def in_conversation(self) -> bool:
        return self._in_conversation

    @property
    def sprite_name(self) -> str:
        return SPRITE_FOR_STATE[self._state]

    def listening_timeout_ms(self) -> int:
        if self._in_conversation:
            return max(self._timeouts.listening_ms, self._timeouts.chat_listening_ms)
        return self._timeouts.listening_ms

    # Inputs

    def wake(self) -> None:
        """Called when Joe's wake word or hotkey is triggered."""
        if self._state is State.DONE:
            self._transition(State.SLEEPING)
        if self._state is not State.SLEEPING:
            log.debug("Ignoring wake() while in state %s", self._state.name)
            return
        self._transition(State.WAKING)

    def heard_command(self, text: str) -> None:
        """Called with one utterance or typed line captured while LISTENING."""
        if self._state is not State.LISTENING:
            log.debug("Ignoring input in state %s", self._state.name)
            return
        if self._transition(State.WORKING):
            self.command_requested.emit(text)

    def submit_text(self, text: str) -> None:
        """Submit a typed chat message, waking Joe into LISTENING if needed."""
        if self._state is State.WORKING:
            log.debug("Ignoring chat input while WORKING")
            return
        if self._state is State.DONE:
            self._transition(State.SLEEPING)
        if self._state is State.SLEEPING:
            self._transition(State.WAKING)
        if self._state in {State.WAKING, State.SPEAKING}:
            self._transition(State.LISTENING)
        self.heard_command(text)

    def begin_speaking(self, keep_listening: bool = False) -> None:
        """Enter SPEAKING while TTS plays, then continue or finish."""
        self._pending_keep_listening = keep_listening
        self._in_conversation = keep_listening
        if not self._transition(State.SPEAKING):
            return
        self._start_timer(self._max_speaking_hold_ms, self._speaking_timed_out)

    def extend_speaking(self) -> None:
        """Reset the speaking hold timer once TTS audio playback actually begins."""
        if self._state is State.SPEAKING:
            self._start_timer(self._max_speaking_hold_ms, self._speaking_timed_out)

    def finish_speaking(self) -> None:
        """Called when Joe finishes speaking aloud."""
        if self._state is not State.SPEAKING:
            return
        if self._pending_keep_listening:
            self._transition(State.LISTENING)
        else:
            self._transition(State.DONE)

    def interrupt_speaking(self) -> bool:
        """Interrupt Joe mid-speech and immediately listen to the user."""
        if self._state is not State.SPEAKING:
            return False
        self._pending_keep_listening = False
        self._in_conversation = True
        return self._transition(State.LISTENING)

    def command_finished(self, keep_listening: bool = False) -> None:
        """Called when an action finishes without TTS playback."""
        if self._state is not State.WORKING:
            return
        if keep_listening:
            self._in_conversation = True
            self._transition(State.LISTENING)
        else:
            self._transition(State.DONE)

    def keep_listening(self) -> None:
        """Restart the listening countdown while the user is actively typing."""
        if self._state is State.LISTENING:
            self._timer.start(max(0, self.listening_timeout_ms()))

    def hold_listening(self, active: bool) -> None:
        """Pause the listening countdown while voice capture is in progress."""
        if self._state is not State.LISTENING:
            return
        if active:
            self._timer.stop()
        else:
            self.keep_listening()

    def hold_waking(self, held: bool) -> None:
        """Keep Joe's wake animation active until his greeting/chime completes."""
        if self._state is not State.WAKING:
            return
        if held:
            self._waking_held = True
            hold_limit = max(self._timeouts.waking_ms, self._max_waking_hold_ms)
            self._start_timer(hold_limit, self._force_leave_waking)
            return

        self._waking_held = False
        elapsed_ms = int((time.monotonic() - self._waking_started) * 1000)
        remaining = self._timeouts.waking_ms - elapsed_ms
        if remaining <= 0:
            self._leave_waking()
        else:
            self._start_timer(remaining, self._leave_waking)

    def sleep(self) -> None:
        """Return Joe to sleep and close the active conversational session."""
        self._in_conversation = False
        self._pending_keep_listening = False
        if self._state is not State.SLEEPING:
            self._transition(State.SLEEPING)

    # Transitions

    def _transition(self, target: State) -> bool:
        if target not in ALLOWED_TRANSITIONS[self._state]:
            log.warning("Rejected transition %s -> %s", self._state.name, target.name)
            return False

        log.info("State %s -> %s", self._state.name, target.name)
        self._state = target
        self._timer.stop()
        if target is State.SLEEPING:
            self._in_conversation = False
            self._pending_keep_listening = False
        if target is State.WAKING:
            self._waking_started = time.monotonic()
            self._waking_held = False
        self._arm_timer_for(target)
        self.state_changed.emit(target)
        return True

    def _arm_timer_for(self, state: State) -> None:
        """Schedule automatic exits from timed states."""
        if state is State.WAKING:
            self._start_timer(self._timeouts.waking_ms, self._leave_waking)
        elif state is State.LISTENING:
            self._start_timer(self.listening_timeout_ms(), self._listening_timed_out)
        elif state is State.DONE:
            self._start_timer(self._timeouts.done_ms, self.sleep)

    def _start_timer(self, interval_ms: int, slot) -> None:
        try:
            self._timer.timeout.disconnect()
        except TypeError:
            pass
        self._timer.timeout.connect(slot)
        self._timer.start(max(0, interval_ms))

    def _leave_waking(self) -> None:
        if self._state is State.WAKING and not self._waking_held:
            self._transition(State.LISTENING)

    def _force_leave_waking(self) -> None:
        if self._state is State.WAKING and self._waking_held:
            hold_limit = max(self._timeouts.waking_ms, self._max_waking_hold_ms)
            log.warning("Waking hold timed out after %d ms; continuing to LISTENING", hold_limit)
            self._waking_held = False
            self._transition(State.LISTENING)

    def _speaking_timed_out(self) -> None:
        if self._state is State.SPEAKING:
            log.warning("Speaking hold timed out after %d ms", self._max_speaking_hold_ms)
            self.finish_speaking()

    def _listening_timed_out(self) -> None:
        if self._state is State.LISTENING:
            log.info(
                "No command heard in %d ms, going back to sleep",
                self.listening_timeout_ms(),
            )
            self._transition(State.SLEEPING)
