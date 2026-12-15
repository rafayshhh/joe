"""Wall time for attention and posture. Speech is sampled separately."""

import math
import random
from dataclasses import dataclass
from enum import StrEnum


class Mode(StrEnum):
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


class Motion:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.mode = Mode.IDLE
        self.expression = None
        self.pose = Pose()
        self.previous = self.next_shift = self.next_blink = 0
        self.blink_at = -1
        self.aim = self.turn = 0
        self.cursor = 0
        self.gesture = -1

    def step(self, t, mouth, reduced=False):
        dt = max(0, min(t - self.previous, 0.1))
        self.previous = t
        if t >= self.next_shift:
            self.next_shift = t + self.rng.uniform(1.4, 4.8)
            self.aim = self.rng.uniform(-5, 5)
            self.turn = self.rng.uniform(-0.033, 0.033)
        if t >= self.next_blink:
            self.blink_at = t if self.next_blink else -1
            self.next_blink = t + self.rng.uniform(2.3, 6.1)
        p = self.pose
        age = t - self.blink_at
        p.blink = 0 if reduced else max(0, min(1, age / 0.075, (0.215 - age) / 0.12))
        brow, smile, attention = EXPRESSIONS.get(self.mode, (0, 0, 0.15))
        if self.expression and self.mode in (Mode.SPEAKING, Mode.RETURNING):
            brow, smile, _ = EXPRESSIONS[self.expression]
        k = 1 - math.exp(-dt * 5)
        p.brow += (brow - p.brow) * k
        p.smile += (smile - p.smile) * k
        nod = math.exp(-(((t - self.gesture - 0.19) / 0.125) ** 2))
        p.yaw += (self.turn * (1 - 0.7 * attention) + self.cursor * 0.017 - p.yaw) * k
        p.pitch += (0.019 * attention - 0.045 * nod - p.pitch) * k
        p.gaze += (self.aim * (1 - 0.85 * attention) + self.cursor * 5 - p.gaze) * (
            1 - math.exp(-dt * 16)
        )
        p.breath = 3.2 * math.sin(1.37 * t + 0.22 * math.sin(0.56 * t))
        if reduced:
            p.yaw = p.pitch = p.gaze = p.breath = 0
        p.jaw, p.round, p.spread, p.contact = mouth
        return p
