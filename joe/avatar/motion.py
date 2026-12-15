"""Wall time for attention and posture. Speech is sampled separately."""

import math
import random
from dataclasses import dataclass
from enum import StrEnum


class Mode(StrEnum):
    SLEEPING = "sleeping"
    ATTENTIVE = "attentive"
    SURPRISED = "surprised"
    DORMANT = "dormant"
    WAKING = "waking"
    IDLE = "idle"
    LISTENING = "listening"
    UNDERSTANDING = "understanding"
    THINKING = "thinking"
    SPEAKING = "speaking"
    INTERRUPTED = "interrupted"
    AMUSED = "amused"
    CURIOUS = "curious"
    SKEPTICAL = "skeptical"
    CONFUSED = "confused"
    CONCERNED = "concerned"
    RETURNING = "returning"


# Brow lift, smile, attention.
EXPRESSIONS = {
    Mode.ATTENTIVE: (0.35, 0, 0.9),
    Mode.SURPRISED: (0.9, 0, 1),
    Mode.SLEEPING: (-0.2, 0, -0.2),
    Mode.AMUSED: (0.2, 0.8, 0.5),
    Mode.CURIOUS: (0.75, 0.1, 0.7),
    Mode.SKEPTICAL: (-0.45, 0.18, 0.6),
    Mode.CONFUSED: (0.45, -0.2, 0.6),
    Mode.CONCERNED: (0.32, -0.45, 0.8),
    Mode.LISTENING: (0.23, 0, 1),
    Mode.THINKING: (-0.35, 0, 0.25),
    Mode.UNDERSTANDING: (0.12, 0, 0.6),
    Mode.INTERRUPTED: (0.36, 0, 1),
    Mode.WAKING: (0.4, 0.1, 0.5),
    Mode.DORMANT: (-0.12, 0, -0.4),
    Mode.SPEAKING: (0.05, 0.1, 0.55),
}


@dataclass
class Pose:
    yaw: float = 0
    pitch: float = 0
    gaze: float = 0
    blink: float = 0
    breath: float = 0
    brow: float = 0
    smile: float = 0
    jaw: float = 0
    round: float = 0
    spread: float = 0
    contact: float = 0
    asymmetry: float = 0
    tilt: float = 0
    gaze_y: float = 0


class Motion:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.mode = Mode.IDLE
        self.expression = None
        self.pose = Pose()
        self.previous = self.next_shift = self.next_blink = 0
        self.blink_at = -1
        self.aim = self.turn = 0
        self.cursor = self.cursor_y = 0
        self.last_mode = self.mode
        self.entered = 0
        self.gesture = -1
        self.next_nod = 0
        self.nod_depth = 1.0
        self.nod_width = 0.15
        self.blink_depth = 1
        self.blink_close, self.blink_open = 0.075, 0.12
        self.last_voice = -1.0
        self.phrase_start = -1.0
        self.peek_until = 0
        self.expression_end = 0
        self.gestures = self.breathing = 1.0

    def react(self, expression, now):
        self.expression = expression
        self.expression_end = now + 2.8

    def step(self, t, mouth, reduced=False):
        dt = max(0, min(t - self.previous, 0.1))
        self.previous = t
        if self.mode != self.last_mode:
            self.entered = t
            self.last_mode = self.mode
            if self.mode == Mode.WAKING:
                self.gesture = t
                self.nod_depth, self.nod_width = 0.65, 0.12
            if self.mode == Mode.LISTENING:
                self.next_nod = t + self.rng.uniform(1.1, 3.6)
            if self.mode == Mode.SPEAKING:
                self.last_voice = self.phrase_start = -1.0
                self.next_nod = t
            if self.mode == Mode.INTERRUPTED:
                self.gesture = -1
        if t >= self.next_shift:
            self.next_shift = t + self.rng.uniform(1.4, 4.8)
            self.aim = self.rng.uniform(-5, 5)
            self.peek_until = t + self.rng.uniform(0.45, 1.35)
            # The head follows the glance in the same direction, more slowly.
            self.turn = self.aim * self.rng.uniform(0.003, 0.0066)
        if t >= self.next_blink:
            self.blink_at = t if self.next_blink else -1
            self.blink_depth = 0.6 if self.rng.random() < 0.22 else 1
            self.blink_close = self.rng.uniform(0.065, 0.085)
            self.blink_open = self.rng.uniform(0.115, 0.17)
            self.next_blink = t + self.rng.uniform(2.3, 6.1)
        p = self.pose
        age = t - self.blink_at
        # Close quickly, hold briefly, then ease the eyelids back open.
        release = (age - self.blink_close - 0.035) / self.blink_open
        phase = max(0, min(1, age / self.blink_close, 1 - release))
        p.blink = 0 if reduced else self.blink_depth * phase**2 * (3 - 2 * phase)
        if self.mode == Mode.SLEEPING:
            p.blink = 1
        # Key a restrained head and brow accent to a stressed vowel following
        # a pause. A closed consonant between syllables is too short to rearm it.
        accent = 0.0
        if self.mode == Mode.SPEAKING:
            if mouth[0] > 0.12:
                if t - self.last_voice > 0.28:
                    self.phrase_start = t
                self.last_voice = t
            if (
                not reduced
                and t >= self.next_nod
                and t - self.phrase_start < 0.5
                and mouth[0] >= 0.53
            ):
                self.gesture = t
                self.nod_depth = self.rng.uniform(0.52, 0.82)
                self.nod_width = self.rng.uniform(0.095, 0.15)
                self.next_nod = t + self.rng.uniform(1.65, 3.2)
            if not reduced:
                accent = math.exp(-(((t - self.gesture - 0.10) / 0.16) ** 2))
        if self.mode == Mode.LISTENING and t >= self.next_nod:
            self.gesture = t
            self.nod_depth = self.rng.uniform(0.52, 1.03)
            self.nod_width = self.rng.uniform(0.11, 0.2)
            self.next_nod = t + self.rng.uniform(3.7, 8.8)
        brow, smile, attention = EXPRESSIONS.get(self.mode, (0, 0, 0.15))
        attitude = self.mode
        if (
            self.expression
            and t < self.expression_end
            and self.mode in (Mode.SPEAKING, Mode.RETURNING)
        ):
            attitude = self.expression
            brow, smile, _ = EXPRESSIONS[attitude]
        asymmetry = {
            Mode.SKEPTICAL: 1,
            Mode.CURIOUS: 0.52,
            Mode.CONFUSED: -0.7,
            Mode.CONCERNED: -0.3,
        }.get(attitude, 0)
        peek = t < self.peek_until and attention < 0.8
        cursor = self.cursor if peek else 0
        aim = self.aim if peek else 0
        looking_up = self.mode == Mode.THINKING and t - self.entered < 2.4
        if looking_up:
            aim = 4 if self.aim >= 0 else -4
            cursor = 0
        vertical = -1 if looking_up else self.cursor_y if peek else 0
        # Hold a small tilt during an expressive beat. Let gaze lead the head.
        tilt = {
            Mode.CURIOUS: 2,
            Mode.SKEPTICAL: -2,
            Mode.CONFUSED: -2,
            Mode.CONCERNED: 1.5,
        }.get(attitude, 0)
        if looking_up:
            tilt = 1.5 if aim > 0 else -1.5
        if self.mode == Mode.SPEAKING and attitude == self.mode:
            tilt = 1.4 if self.turn > 0.018 else -1.4 if self.turn < -0.018 else 0
        k = 1 - math.exp(-dt * 5)
        p.asymmetry += (asymmetry - p.asymmetry) * k
        p.brow += (brow + 0.48 * accent * self.gestures - p.brow) * k
        p.smile += (smile - p.smile) * k
        nod = self.nod_depth * math.exp(
            -(((t - self.gesture - 1.55 * self.nod_width) / self.nod_width) ** 2)
        )
        turn = self.turn if peek or looking_up else self.turn * 0.18
        p.yaw += (turn * (1 - 0.7 * attention) + cursor * 0.017 - p.yaw) * k
        p.pitch += (0.019 * attention - 0.045 * nod * self.gestures - p.pitch) * k
        p.tilt += (tilt * self.gestures - p.tilt) * k
        p.gaze_y += (vertical - p.gaze_y) * (1 - math.exp(-dt * 14))
        p.gaze += (aim * (1 - 0.85 * attention) + cursor * 5 - p.gaze) * (
            1 - math.exp(-dt * 16)
        )
        p.breath = self.breathing * 3.2 * math.sin(1.37 * t + 0.22 * math.sin(0.56 * t))
        if reduced:
            p.yaw = p.pitch = p.gaze = p.gaze_y = p.breath = p.tilt = 0
        p.jaw, p.round, p.spread, p.contact = mouth
        return p
