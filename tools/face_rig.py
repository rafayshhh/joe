"""Offline US-English SAPI track and an original, projected diagnostic head."""

import math
import random
from bisect import bisect_right
from pathlib import Path

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QRadialGradient


def target(code):
    # Jaw, lip rounding, lip spread, lower-lip contact.
    if code in (0, 21):
        return (0, 0, 0, 0)
    if code == 18:
        return (0.12, 0, 0.25, 1)
    if code in (7, 8, 10, 16, 17):
        return (0.43 if code != 8 else 0.65, 1, 0, 0)
    if code in (1, 2, 3, 9, 11):
        return (0.93, 0.22 if code == 3 else 0, 0.1, 0)
    if code in (4, 6):
        return (0.4, 0, 1, 0)
    return (0.23, 0, 0.35, 0)


def ease(t):
    t = max(0, min(t, 1))
    return t * t * (3 - 2 * t)


class Track:
    def __init__(self, rows, seed=None):
        if not rows or any(t < 0 or not 0 <= v <= 21 for t, v in rows):
            raise ValueError("Missing or invalid speech events")
        # Some diphthongs emit two codes at one instant. Last event wins.
        self.codes = dict(rows)
        self.times = sorted(self.codes)
        self.rng = random.Random(seed)
        self.blinks = [self.rng.uniform(0.95, 2.25)]

    @classmethod
    def load(cls, folder: Path, seed=None):
        lines = (folder / "cues.csv").read_text().splitlines()
        return cls([tuple(map(int, line.split(","))) for line in lines], seed)

    def mouth(self, ms):
        i = bisect_right(self.times, ms) - 1
        if i < 0:
            return target(0)
        start = self.times[i]
        code = self.codes[start]
        end = self.times[i + 1] if i + 1 < len(self.times) else start + 180
        if ms >= end:
            return target(0)
        a = target(code)
        b = target(self.codes.get(end, 0))
        # Anticipate the next sound while retaining the start of each closure.
        blend = ease(1 - (end - ms) / min(78, (end - start) * 0.55))
        return tuple(x + (y - x) * blend for x, y in zip(a, b))

    def blink(self, t):
        while self.blinks[-1] < t:
            self.blinks.append(self.blinks[-1] + self.rng.uniform(2.45, 5.4))
        i = bisect_right(self.blinks, t)
        if not i:
            return 0
        dt = t - self.blinks[i - 1]
        return ease(dt / 0.068) * (1 - ease((dt - 0.085) / 0.127))


def render(track, ms, size=320, listening=False):
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 320, size / 320)
    p.setPen(Qt.PenStyle.NoPen)
    t = ms / 1000
    jaw, rounding, spread, contact = target(0) if listening else track.mouth(ms)
    blink = track.blink(t)
    breath = math.sin(t * 1.41) * 1.8
    yaw = 0.09 * math.sin(t * 1.17) + 0.024 * math.sin(t * 2.4)
    pitch = 0.037 * math.sin(t * 1.94) - (0.05 if listening else 0)
    p.translate(160, 134 + breath)

    def xy(x, y, z=0):
        # Orthographic yaw and pitch. Nose, eyes and jaw have different depths.
        depth = z * math.cos(yaw) - x * math.sin(yaw)
        return QPointF(x * math.cos(yaw) + z * math.sin(yaw),
                       y * math.cos(pitch) - depth * math.sin(pitch))

    def oval(x, y, z, rx, ry, color):
        p.setBrush(QColor(color) if isinstance(color, str) else color)
        p.drawEllipse(xy(x, y, z), rx, ry)

    def shade(x, y, radius, light, dark):
        g = QRadialGradient(x, y, radius)
        g.setColorAt(0, QColor(light))
        g.setColorAt(1, QColor(dark))
        return g

    oval(0, 196 + breath, 0, 147, 93, shade(-70, 121, 158, "#52343d", "#100f17"))
    oval(0, 114, 0, 40, 60, "#4b2924")
    oval(0, 133, 0, 61, 26, "#19151c")
    p.rotate(1.5 * math.sin(0.97 * t))
    for side in (-1, 1):
        oval(66 * side, 6, 6, 11, 21, "#884c3b")
    hair = "#21171a"
    oval(0, -32, 0, 73, 84, hair)
    oval(0, 5, 12, 67, 96 + jaw * 5, shade(-24, -26, 104, "#eab78c", "#60332b"))
    oval(-11, -81, 23, 59, 26, hair)
    oval(38, -78, 20, 32, 22, hair)
    # Wrapped beard surface with an articulated chin.
    beard = QPainterPath(xy(-65, 8, 14))
    beard.cubicTo(xy(-52, 69, 35), xy(42, 75, 35), xy(65, 8, 14))
    beard.cubicTo(xy(58, 137 + jaw * 8, 30), xy(-58, 137 + jaw * 8, 30), xy(-65, 8, 14))
    p.fillPath(beard, shade(-22, 52, 72, "#493131", "#20171a"))
    for side in (-1, 1):
        x = side * 28
        y = -9 + side * 0.65
        oval(x, y, 53, 22, 14, shade(x, y, 22, "#64352f", "#00000000"))
        oval(x, y - 13 - listening * 2, 58, 19, 3.4, hair)
        h = 6.4 * (1 - blink)
        oval(x, y, 55, 15, h + 1, "#45262a")
        if h > 0.1:
            oval(x, y, 55, 14, h, "#d4bbaa")
            p.save()
            clip = QPainterPath()
            clip.addEllipse(xy(x, y, 55), 14, h)
            p.setClipPath(clip)
            gaze = -yaw * 46 + 1.4 * math.tanh(6 * math.sin(t * 1.32))
            oval(x + gaze, y, 57, 6.8, 7, "#50382e")
            oval(x + gaze, y, 58, 3.8, 4.5, "#171317")
            oval(x + gaze - 2, y - 2, 59, 1.4, 1.4, "#ffefe1")
            p.restore()
    oval(0, 10, 70, 9, 20, shade(-5, 5, 26, "#e6ac84", "#995643"))
    oval(0, 24, 78, 13, 6, shade(-4, 21, 14, "#edb58e", "#82402e"))
    for side in (-1, 1):
        oval(side * 7, 27, 77, 3.8, 1.5, "#562a25")
        oval(side * 11, 43, 60, 16, 6, "#50312b")
    width = 19 - 9 * rounding + 5 * spread
    opening = 10 * jaw
    y = 50 + opening * 0.68
    z = 62 + rounding * 8
    oval(0, y, z, width + 2, opening + 3.4, "#9b554a")
    oval(0, y, z, width, opening + 0.85, "#32151d")
    if jaw > 0.08:
        oval(0, y - opening * 0.55, z, width * 0.72,
             min(2.1, opening * 0.34 + contact), "#ebceaf")
    if jaw > 0.32:
        oval(0, y + opening * 0.53, z, width * 0.62, opening * 0.28, "#913b45")
    p.end()
    return image
