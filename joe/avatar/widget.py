"""Qt compositor adapter. The desktop shell owns focus, position and sizing."""

import logging
import os
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import QWidget

from .assets import Portrait
from .motion import Mode, Motion
from .pixel import PixelSurface
from .speech import REST
from .surface import Surface

log = logging.getLogger(__name__)

STATES = {
    "SLEEPING": Mode.DORMANT,
    "WAKING": Mode.WAKING,
    "LISTENING": Mode.LISTENING,
    "WORKING": Mode.THINKING,
    "SPEAKING": Mode.SPEAKING,
    "DONE": Mode.RETURNING,
}
EMOTIONS = {
    "playful": Mode.AMUSED,
    "playful_tease": Mode.AMUSED,
    "attentive": Mode.ATTENTIVE,
    "empathetic": Mode.CONCERNED,
    "guarded_deflection": Mode.SKEPTICAL,
    "surprised": Mode.SURPRISED,
    "curious": Mode.CURIOUS,
    "reflective": Mode.THINKING,
    "confused": Mode.CONFUSED,
}


def create_renderer(config, parent):
    from joe.ui.hologram import HologramRenderer

    requested = os.environ.get("JOE_RENDERER", config.hologram.avatar)
    if requested != "legacy":
        for name in (
            ("portrait", "pixel") if requested == "portrait" else ("pixel", "portrait")
        ):
            try:
                portrait = Portrait.load(config.root / "assets" / name)
                return PortraitWidget(config, portrait, parent)
            except (OSError, ValueError) as exc:
                log.warning("Avatar %s unavailable (%s)", name, type(exc).__name__)
    return HologramRenderer(config, parent)


class PortraitWidget(QWidget):
    def __init__(self, config, portrait, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.settings = config.hologram
        self.reduced = config.ui.reduced_motion
        self.motion = Motion()
        self.portrait = portrait
        self.surface = None
        self.mouth = REST
        self.began = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.dragging = self.hovered = False
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.cost = 0
        self.frames = 0
        self.configure(self.settings)

    def configure(self, settings):
        self.settings = settings
        self.motion.breathing = settings.breathing
        self.motion.gestures = settings.gestures
        if not settings.cursor_tracking:
            self.motion.cursor = self.motion.cursor_y = 0
        limit = {"high": 60, "low": 18}.get(settings.quality, 30)
        self.interval = round(1000 / max(1, min(limit, settings.fps)))
        self.timer.setInterval(self.interval)
        self.update()

    def select(self, portrait):
        self.portrait = portrait
        self.surface = None
        self.set_display_size(self.width())
        self.update()

    def set_display_size(self, size):
        if self.portrait.anchors["projection"] == "pixel-layers":
            if self.surface is None:
                self.surface = PixelSurface(self.portrait)
            return
        limit = 180 if self.settings.quality == "low" else 240
        size = min(limit, max(160, size))
        if not self.surface or self.surface.size != size:
            self.surface = Surface(self.portrait, size)

    def showEvent(self, event):
        self.timer.start(self.interval)

    def hideEvent(self, event):
        self.timer.stop()

    def shutdown(self):
        self.timer.stop()

    def set_state(self, state):
        previous = self.motion.mode
        self.motion.mode = STATES.get(state.name, Mode.IDLE)
        if self.motion.mode != Mode.DORMANT and self.timer.isActive():
            self.timer.setInterval(self.interval)
        if self.motion.mode == Mode.LISTENING and previous == Mode.SPEAKING:
            self.motion.mode = Mode.INTERRUPTED
            self.mouth = REST
            QTimer.singleShot(220, self._recover)
        self.update()

    def _recover(self):
        if self.motion.mode == Mode.INTERRUPTED:
            self.motion.mode = Mode.LISTENING

    def set_emotion(self, emotion):
        self.motion.react(EMOTIONS.get(emotion), time.monotonic() - self.began)

    def set_speaking(self, speaking):
        if not speaking:
            self.mouth = REST
            self.update()

    def set_articulation(self, controls):
        if self.settings.lip_sync:
            self.mouth = controls

    def set_cursor_offset(self, x, y):
        self.motion.cursor = max(-1.0, min(1.0, x))
        self.motion.cursor_y = max(-1.0, min(1.0, y))

    def set_hovered(self, active):
        self.hovered = active

    def set_dragging(self, active):
        self.dragging = active
        if not active:
            self.motion.cursor = self.motion.cursor_y = 0

    def set_drag_velocity(self, speed):
        self.motion.cursor = max(-1.0, min(1.0, speed / 35))

    def trigger_joe_gesture(self):
        self.motion.gesture = time.monotonic() - self.began

    def trigger_click_reaction(self, point):
        self.trigger_joe_gesture()

    def trigger_error_glitch(self):
        self.motion.react(Mode.CONCERNED, time.monotonic() - self.began)

    def paintEvent(self, event):
        paint_started = time.perf_counter()
        start = time.monotonic()
        if self.surface is None:
            self.set_display_size(self.width())
        pose = self.motion.step(start - self.began, self.mouth, self.reduced)
        if isinstance(self.surface, PixelSurface):
            density = round(self.width() * self.devicePixelRatioF() / self.surface.size)
            frame = self.surface.render(pose, density)
        else:
            frame = self.surface.render(pose)
        painter = QPainter(self)
        painter.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform,
            not isinstance(self.surface, PixelSurface),
        )
        dormant = self.motion.mode == Mode.DORMANT and not self.hovered
        painter.setOpacity(
            self.settings.idle_opacity if dormant else self.settings.active_opacity
        )
        painter.drawImage(self.rect(), frame)
        painter.end()
        self.frames += 1
        self.cost = 0.9 * self.cost + 0.1 * (time.perf_counter() - paint_started) * 1000
        floor = self.interval
        if self.mouth == REST:
            if dormant:
                floor = 180
            elif self.motion.mode in (Mode.IDLE, Mode.RETURNING):
                floor = max(65, self.interval)
        desired = max(floor, min(160, round(self.cost * 2)))
        if abs(self.timer.interval() - desired) > 5:
            self.timer.setInterval(desired)
