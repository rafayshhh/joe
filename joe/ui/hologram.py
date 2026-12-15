"""Legacy sprite and procedural fallback renderer for Joe."""

from __future__ import annotations

import json
import logging
import math
import random
import time
from enum import Enum, auto
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QTransform,
)
from PyQt6.QtWidgets import QWidget

from joe.core.config import Config
from joe.core.state import State

log = logging.getLogger(__name__)

_VALID_MOUTH_SHAPES = frozenset({"closed", "small", "o", "wide"})


class HologramMood(Enum):
    SLEEPING = auto()
    WAKING = auto()
    LISTENING = auto()
    SPEAKING = auto()
    WORKING = auto()
    HAPPY = auto()


_MOOD_LABELS: dict[HologramMood, str] = {
    HologramMood.SLEEPING: "JOE // STANDBY",
    HologramMood.WAKING: "JOE // ONLINE",
    HologramMood.LISTENING: "JOE // LISTENING",
    HologramMood.SPEAKING: "JOE // SPEAKING",
    HologramMood.WORKING: "JOE // ANALYZING",
    HologramMood.HAPPY: "JOE // VERIFIED",
}


class _Particle:
    __slots__ = ("alpha", "glyph", "is_mote", "phase", "r", "vx", "vy", "x", "y")

    def __init__(self, rng: random.Random) -> None:
        self.reset(rng, initial=True)

    def reset(self, rng: random.Random, initial: bool = False) -> None:
        self.x = rng.uniform(0.14, 0.86)
        self.y = rng.uniform(0.08, 0.94) if initial else rng.uniform(0.84, 0.97)
        self.vx = rng.uniform(-0.0018, 0.0018)
        self.vy = -rng.uniform(0.004, 0.011)
        self.r = rng.uniform(1.0, 2.3)
        self.alpha = rng.uniform(0.22, 0.65)
        self.phase = rng.uniform(0.0, math.pi * 2.0)
        self.is_mote = rng.random() < 0.35
        self.glyph = rng.choice(("0x4D", "PE", "SHA", "IOC", "NET", "FF"))


class _Ripple:
    __slots__ = ("progress", "x", "y")

    def __init__(self, x: float, y: float) -> None:
        self.x = x
        self.y = y
        self.progress = 0.0


def make_joe_tray_icon(size: int = 64) -> QIcon:
    """Render a crisp Obsidian Black & Crimson Red Joe badge for the system tray."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx, cy = size / 2.0, size / 2.0
    grad = QRadialGradient(cx, cy, size * 0.48)
    grad.setColorAt(0.0, QColor(255, 42, 60, 215))
    grad.setColorAt(0.68, QColor(20, 10, 14, 240))
    grad.setColorAt(1.0, QColor(9, 9, 13, 0))
    p.setBrush(grad)
    p.setPen(QPen(QColor("#ff3b4e"), 2.0))
    p.drawEllipse(QRectF(4, 4, size - 8, size - 8))
    p.setPen(QColor("#f5f2f4"))
    font = QFont("Consolas", max(10, int(size * 0.36)), QFont.Weight.Bold)
    p.setFont(font)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "J")
    p.end()
    return QIcon(pm)


def _tint_pixmap(src: QPixmap, color: QColor) -> QPixmap:
    """Create a tinted silhouette pixmap for RGB chromatic aberration ghosts."""
    tinted = QPixmap(src.size())
    tinted.setDevicePixelRatio(src.devicePixelRatio())
    tinted.fill(Qt.GlobalColor.transparent)
    p = QPainter(tinted)
    p.drawPixmap(0, 0, src)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(tinted.rect(), color)
    p.end()
    return tinted


class HologramRenderer(QWidget):
    """Legacy interactive sprite canvas."""

    def __init__(self, config: Config, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._reduced_motion = config.ui.reduced_motion
        self._size = config.sprite_size
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._mood = HologramMood.SLEEPING
        self._speaking = False
        self._speech_level = 0.0
        self._smooth_speech = 0.0
        self._mouth_shape = "closed"
        self._prev_mouth_shape = "closed"
        self._mouth_blend = 1.0
        self._expr_blend = 0.0
        self._target_expr = "idle"
        self._active_expr = "idle"

        self._hovered = False
        self._hover_alpha = 0.0
        self._dragging = False
        self._drag_tilt = 0.0
        self._target_drag_tilt = 0.0
        self._error_glitch_ticks = 0
        self._glitch_ticks = 0
        self._click_pulse = 0.0
        self._click_smirk_timer = 0.0
        self._success_pulse = 0.0
        self._ripples: list[_Ripple] = []

        self._cursor_target_x = 0.0
        self._cursor_target_y = 0.0
        self._cursor_x = 0.0
        self._cursor_y = 0.0
        self._glance_x = 0.0
        self._next_glance_at = 3.0
        self._saccade_x = 0.0
        self._saccade_y = 0.0
        self._next_saccade_at = 1.1

        self._rng = random.Random()
        self._particles = [_Particle(self._rng) for _ in range(20)]

        self._phase = 0.0
        self._hud_angle = 0.0
        self._scan_offset = 0.0
        self._scale = 0.94
        self._target_scale = 0.94
        self._opacity = config.hologram.idle_opacity
        self._target_opacity = config.hologram.idle_opacity
        self._materialize = 1.0
        self._materialize_dir = 0
        self._flicker_mul = 1.0
        self._blink_timer = 0.0
        self._next_blink_at = 3.2
        self._double_blink_queued = False
        self._last_tick_ts = time.perf_counter()

        # Asset-backed photorealistic sprite cache
        self._raw_images: dict[str, QImage] = {}
        self._scaled_pixmaps: dict[str, QPixmap] = {}
        self._ghost_crimson: QPixmap | None = None
        self._ghost_dark_rose: QPixmap | None = None
        self._ghost_white: QPixmap | None = None
        self._landmarks: dict[str, object] = {
            "left_eye": [0.4336, 0.3594],
            "right_eye": [0.5625, 0.3574],
            "mouth_center": [0.5, 0.5],
        }
        self._assets_loaded = False
        self._cached_scale_key: tuple[int, float] | None = None
        self._load_assets()

        fps = 10 if self._reduced_motion else max(15, min(60, int(config.hologram.fps)))
        self._timer = QTimer(self)
        self._timer.setInterval(max(16, int(1000 / fps)))
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    @property
    def has_photo_assets(self) -> bool:
        """True when photorealistic Joe portrait sprites are loaded."""
        return self._assets_loaded

    def _load_assets(self) -> None:
        asset_dir = Path(self._config.root) / "assets" / "hologram"
        portrait_dir = asset_dir / "noir"
        poses_file = asset_dir / "poses.json"
        if not poses_file.is_file():
            return
        try:
            meta = json.loads(poses_file.read_text(encoding="utf-8"))
            if isinstance(meta.get("landmarks"), dict):
                self._landmarks.update(meta["landmarks"])
            names = {
                "idle": "idle.png",
                "listening": "listening.png",
                "thinking": "thinking.png",
                "smirk": "smirk.png",
                "blink": "blink.png",
                "speaking_closed": "speaking_closed.png",
                "speaking_small": "speaking_small.png",
                "speaking_o": "speaking_o.png",
                "speaking_wide": "speaking_wide.png",
            }
            for key, filename in names.items():
                p = portrait_dir / filename
                if not p.is_file():
                    p = asset_dir / filename
                if p.is_file():
                    img = QImage(str(p))
                    if not img.isNull():
                        self._raw_images[key] = img.convertToFormat(
                            QImage.Format.Format_ARGB32_Premultiplied
                        )
            self._assets_loaded = "idle" in self._raw_images
            if self._assets_loaded:
                self._rebuild_scaled_pixmaps()
        except Exception as exc:  # pragma: no cover - defensive fallback
            log.warning("Could not load Joe hologram sprites, using fallback: %s", exc)
            self._assets_loaded = False

    def _rebuild_scaled_pixmaps(self) -> None:
        if not self._assets_loaded:
            return
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
        # Scale once per size/DPI change. The source sprites contain the fine
        # face detail; upscaling every paint pass would blur it and waste CPU.
        portrait_px = max(64, round(self._size * 0.84 * dpr))
        key = (portrait_px, round(dpr, 3))
        if self._cached_scale_key == key:
            return
        self._cached_scale_key = key
        self._scaled_pixmaps.clear()
        for name, img in self._raw_images.items():
            scaled = img.scaled(
                portrait_px,
                portrait_px,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pm = QPixmap.fromImage(scaled)
            pm.setDevicePixelRatio(dpr)
            self._scaled_pixmaps[name] = pm

        base_pm = self._scaled_pixmaps.get("idle")
        if base_pm is not None:
            self._ghost_crimson = _tint_pixmap(base_pm, QColor(255, 42, 60, 170))
            self._ghost_dark_rose = _tint_pixmap(base_pm, QColor(160, 14, 42, 155))
            self._ghost_white = _tint_pixmap(base_pm, QColor(245, 220, 225, 130))

    def set_display_size(self, size: int) -> None:
        self._size = max(96, int(size))
        self.setFixedSize(self._size, self._size)
        self._rebuild_scaled_pixmaps()
        self.update()

    def set_state(self, state: State) -> None:
        if state is State.SLEEPING:
            self._mood = HologramMood.SLEEPING
            self._target_expr = "idle"
            self._target_scale = 0.94
            self._target_opacity = self._config.hologram.idle_opacity
            self._materialize_dir = -1
            self.set_speaking(False)
        elif state is State.WAKING:
            self._mood = HologramMood.WAKING
            self._target_expr = "idle"
            self._target_scale = 1.04
            self._target_opacity = self._config.hologram.active_opacity
            self._materialize = 0.20
            self._materialize_dir = 1
            self._trigger_glitch(8)
        elif state is State.LISTENING:
            self._mood = HologramMood.LISTENING
            self._target_expr = "listening"
            self._target_scale = 1.05
            self._target_opacity = self._config.hologram.active_opacity
            self._materialize_dir = 1
        elif state is State.WORKING:
            self._mood = HologramMood.WORKING
            self._target_expr = "thinking"
            self._target_scale = 1.03
            self._target_opacity = self._config.hologram.active_opacity
            self._trigger_glitch(5)
        elif state is State.SPEAKING:
            self._mood = HologramMood.SPEAKING
            self._target_expr = "idle"
            self._target_scale = 1.06
            self._target_opacity = self._config.hologram.active_opacity
        elif state is State.DONE:
            self._mood = HologramMood.HAPPY
            self._target_expr = "smirk"
            self._target_scale = 1.02
            self._target_opacity = self._config.hologram.active_opacity
            self._success_pulse = 1.0
            self.set_speaking(False)

    def set_emotion(self, emotion: str) -> None:
        if emotion == "error":
            self.trigger_error_glitch()
        elif emotion in {"playful", "playful_tease", "proud_warmth", "warm"}:
            self._success_pulse = 0.75
            self._target_expr = "smirk"
        elif emotion in {"attentive", "reflective"}:
            self._target_expr = "thinking"
            self._trigger_glitch(3)

    def set_speaking(self, speaking: bool) -> None:
        self._speaking = speaking
        if speaking:
            self._trigger_glitch(4)
        else:
            self._speech_level = 0.0
            self._smooth_speech = 0.0
            self._mouth_shape = "closed"
            self._prev_mouth_shape = "closed"
            self._mouth_blend = 1.0

    def set_speech_level(self, level: float) -> None:
        self.set_speech_frame(level, self._mouth_shape_from_level(level))

    def set_speech_frame(self, level: float, mouth_shape: str = "closed") -> None:
        self._speech_level = max(0.0, min(1.0, float(level)))
        next_shape = mouth_shape if mouth_shape in _VALID_MOUTH_SHAPES else "closed"
        if next_shape != self._mouth_shape:
            self._prev_mouth_shape = self._mouth_shape
            self._mouth_shape = next_shape
            self._mouth_blend = 0.0

    @staticmethod
    def _mouth_shape_from_level(level: float) -> str:
        if level < 0.08:
            return "closed"
        if level < 0.35:
            return "small"
        if level < 0.68:
            return "o"
        return "wide"

    def set_hovered(self, hovered: bool) -> None:
        self._hovered = hovered
        if hovered and self._mood is HologramMood.SLEEPING:
            self._target_opacity = min(0.96, self._config.hologram.idle_opacity + 0.24)
        elif not hovered and self._mood is HologramMood.SLEEPING:
            self._target_opacity = self._config.hologram.idle_opacity

    def set_dragging(self, dragging: bool) -> None:
        self._dragging = dragging
        if dragging:
            self._trigger_glitch(6)
        else:
            self._target_drag_tilt = 0.0

    def set_drag_velocity(self, vx: float) -> None:
        """Apply horizontal drag velocity so Joe sways with natural inertia."""
        self._target_drag_tilt = max(-8.0, min(8.0, -float(vx) * 0.22))

    def set_cursor_offset(self, nx: float, ny: float) -> None:
        if not self._config.hologram.cursor_tracking:
            self._cursor_target_x = 0.0
            self._cursor_target_y = 0.0
            return
        self._cursor_target_x = max(-1.0, min(1.0, float(nx)))
        self._cursor_target_y = max(-1.0, min(1.0, float(ny)))

    def trigger_click_reaction(self, local_pos: QPointF | None = None) -> None:
        self._click_pulse = 1.0
        self._click_smirk_timer = 0.9
        rx = local_pos.x() / max(1.0, float(self._size)) if local_pos is not None else 0.5
        ry = local_pos.y() / max(1.0, float(self._size)) if local_pos is not None else 0.48
        self._ripples.append(_Ripple(rx, ry))
        if len(self._ripples) > 4:
            self._ripples.pop(0)
        self._trigger_glitch(5)

    def trigger_error_glitch(self) -> None:
        self._error_glitch_ticks = 12
        self._trigger_glitch(10)

    def trigger_joe_gesture(self) -> None:
        """Interactive focus reaction (leaning in + HUD pulse + ripple)."""
        self._click_pulse = 1.0
        self._click_smirk_timer = 1.1
        self._ripples.append(_Ripple(0.5, 0.45))
        self._target_scale = 1.09
        self._target_opacity = self._config.hologram.active_opacity
        self._trigger_glitch(8)

    def shutdown(self) -> None:
        self._timer.stop()

    def _trigger_glitch(self, ticks: int) -> None:
        if self._config.hologram.glitch_effects and self._config.hologram.glitch_intensity > 0.0:
            self._glitch_ticks = max(self._glitch_ticks, ticks)

    def _tick(self) -> None:
        if not self.isVisible():
            self._last_tick_ts = time.perf_counter()
            return
        if self._reduced_motion:
            self._last_tick_ts = time.perf_counter()
            self._active_expr = self._target_expr
            self._expr_blend = 0.0
            self._mouth_blend = 1.0
            self._opacity = self._target_opacity
            self._scale = self._target_scale
            self._materialize = 1.0
            self._materialize_dir = 0
            self._glitch_ticks = 0
            self._error_glitch_ticks = 0
            self.update()
            return
        now = time.perf_counter()
        dt = max(0.005, min(0.1, now - self._last_tick_ts))
        self._last_tick_ts = now

        self._phase += dt * 2.2
        hud_speed = 46.0 if self._mood is HologramMood.WORKING else (30.0 if self._hovered else 11.0)
        self._hud_angle = (self._hud_angle + dt * hud_speed) % 360.0
        self._scan_offset = (self._scan_offset + dt * 32.0) % 12.0

        mat_s = max(0.25, self._config.hologram.materialize_ms / 1000.0)
        if self._materialize_dir > 0:
            self._materialize = min(1.0, self._materialize + dt / mat_s)
            if self._materialize >= 1.0:
                self._materialize_dir = 0
        elif self._materialize_dir < 0:
            self._materialize = max(0.36, self._materialize - dt / mat_s)
            if self._materialize <= 0.36:
                self._materialize_dir = 0
        elif self._mood is HologramMood.SLEEPING:
            self._materialize = 0.36
        else:
            self._materialize = 1.0

        self._hover_alpha += ((1.0 if self._hovered else 0.0) - self._hover_alpha) * 0.16
        self._drag_tilt += (self._target_drag_tilt - self._drag_tilt) * 0.18
        self._target_drag_tilt *= 0.86

        # Smooth crossfades for mouth & expression
        self._mouth_blend = min(1.0, self._mouth_blend + dt * 20.0)
        if self._click_smirk_timer > 0.0:
            self._click_smirk_timer = max(0.0, self._click_smirk_timer - dt)
        effective_target = "smirk" if self._click_smirk_timer > 0.0 and not self._speaking else self._target_expr
        if self._active_expr != effective_target:
            self._expr_blend = min(1.0, self._expr_blend + dt * 5.5)
            if self._expr_blend >= 1.0:
                self._active_expr = effective_target
                self._expr_blend = 0.0

        self._cursor_x += (self._cursor_target_x - self._cursor_x) * 0.14
        self._cursor_y += (self._cursor_target_y - self._cursor_y) * 0.14

        # Natural micro-saccades for realistic eye life
        self._next_saccade_at -= dt
        if self._next_saccade_at <= 0.0:
            self._saccade_x = self._rng.uniform(-0.18, 0.18)
            self._saccade_y = self._rng.uniform(-0.10, 0.10)
            self._next_saccade_at = self._rng.uniform(0.8, 2.2)

        if self._mood is HologramMood.SLEEPING:
            self._next_glance_at -= dt
            if self._next_glance_at <= 0.0:
                self._glance_x = self._rng.uniform(-0.45, 0.45)
                self._next_glance_at = self._rng.uniform(3.0, 7.0)
        else:
            self._glance_x *= 0.85

        desired_scale = (
            self._target_scale
            + (0.045 if self._hovered else 0.0)
            + (0.028 * self._click_pulse)
        )
        if self._speaking:
            target_lvl = (
                self._speech_level
                if self._speech_level > 0.01
                else (0.35 + 0.25 * abs(math.sin(self._phase * 4.0)))
            )
            self._smooth_speech += (target_lvl - self._smooth_speech) * 0.48
            desired_scale += 0.018 * self._smooth_speech
        else:
            self._smooth_speech *= 0.6

        self._scale += (desired_scale - self._scale) * 0.16
        self._opacity += (self._target_opacity - self._opacity) * 0.16
        self._click_pulse = max(0.0, self._click_pulse - dt * 2.6)
        self._success_pulse = max(0.0, self._success_pulse - dt * 1.4)

        # Update click ripples
        if self._ripples:
            for r in self._ripples:
                r.progress += dt * 1.9
            self._ripples = [r for r in self._ripples if r.progress < 1.0]

        self._blink_timer += dt
        if self._blink_timer >= self._next_blink_at + 0.15:
            self._blink_timer = 0.0
            if self._double_blink_queued:
                self._double_blink_queued = False
                self._next_blink_at = 0.18
            else:
                self._double_blink_queued = self._rng.random() < 0.22
                self._next_blink_at = self._rng.uniform(2.3, 5.6)

        flick = self._config.hologram.flicker_amount
        self._flicker_mul = 1.0 - self._rng.uniform(0.0, flick) if flick > 0.0 else 1.0

        if self._glitch_ticks > 0:
            self._glitch_ticks -= 1
        if self._error_glitch_ticks > 0:
            self._error_glitch_ticks -= 1

        if self._config.hologram.particles:
            for pt in self._particles:
                pt.x += pt.vx + 0.0008 * math.sin(self._phase + pt.phase)
                pt.y += pt.vy
                if pt.y < 0.06 or pt.x < 0.06 or pt.x > 0.94:
                    pt.reset(self._rng, initial=False)

        self.update()

    def _blink_weight(self) -> float:
        if self._blink_timer < self._next_blink_at:
            return 0.0
        elapsed = self._blink_timer - self._next_blink_at
        return max(0.0, min(1.0, 1.0 - abs(elapsed - 0.075) / 0.075))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w = float(self.width())
        h = float(self.height())
        if w <= 0 or h <= 0:
            p.end()
            return

        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.restore()

        is_err = self._error_glitch_ticks > 0
        primary = QColor("#ff1744") if is_err else QColor("#ff2a3c")
        amber = QColor("#ff9f43")
        alpha_master = max(0.0, min(1.0, self._opacity * self._flicker_mul * self._materialize))
        p.setOpacity(alpha_master)

        cx = w * 0.5
        base_y = h * 0.92

        # 1. Volumetric crimson-noir emitter cone & base ring
        cone_grad = QLinearGradient(cx, base_y, cx, h * 0.14)
        cone_grad.setColorAt(0.0, QColor(primary.red(), primary.green(), primary.blue(), 105))
        cone_grad.setColorAt(0.50, QColor(primary.red(), primary.green(), primary.blue(), 28))
        cone_grad.setColorAt(1.0, QColor(primary.red(), primary.green(), primary.blue(), 0))
        cone = QPainterPath()
        cone.moveTo(cx - w * 0.19, base_y)
        cone.lineTo(cx - w * 0.42, h * 0.14)
        cone.lineTo(cx + w * 0.42, h * 0.14)
        cone.lineTo(cx + w * 0.19, base_y)
        cone.closeSubpath()
        p.fillPath(cone, cone_grad)

        p.setPen(QPen(QColor(primary.red(), primary.green(), primary.blue(), 210), 2.0))
        p.setBrush(QColor(18, 6, 10, 140))
        p.drawEllipse(QRectF(cx - w * 0.24, base_y - h * 0.03, w * 0.48, h * 0.06))

        # 2. Back-layer Forensic HUD Ring (depth parallax opposite cursor)
        p.save()
        p.translate(cx - self._cursor_x * w * 0.018, h * 0.46 - self._cursor_y * h * 0.014)
        p.rotate(self._hud_angle)
        hud_r = min(w, h) * (0.40 if self._hovered else 0.37)
        hud_pen = QPen(
            QColor(primary.red(), primary.green(), primary.blue(), 120 if self._hovered else 65),
            1.3,
        )
        hud_pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(hud_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(-hud_r, -hud_r, hud_r * 2, hud_r * 2))
        p.restore()

        # 3. Joe Figure with 2.5D Perspective Head-Turn + Drag Velocity Sway
        breath = math.sin(self._phase) + 0.35 * math.sin(self._phase * 0.5)
        bob_y = breath * h * 0.010
        glitch_x = (
            self._rng.uniform(-4.5, 4.5) * self._config.hologram.glitch_intensity
            if self._glitch_ticks > 0
            else 0.0
        )
        tilt_deg = self._cursor_x * 2.4 + self._drag_tilt + (self._rng.uniform(-1.5, 1.5) if self._dragging else 0.0)

        p.save()
        p.translate(
            cx + self._cursor_x * w * 0.024 + glitch_x,
            h * 0.49 + bob_y + self._cursor_y * h * 0.018,
        )
        # 2.5D projective foreshortening transform
        persp = QTransform(
            self._scale * (1.0 - abs(self._cursor_x) * 0.035),
            self._cursor_y * 0.022,
            self._cursor_x * 0.028,
            self._scale * (1.0 - abs(self._cursor_y) * 0.025),
            0.0,
            0.0,
        )
        persp.rotate(tilt_deg)
        p.setTransform(persp, combine=True)

        if self._assets_loaded:
            self._draw_photo_joe(p, primary, alpha_master, is_err)
        else:
            self._draw_fallback_figure(p, w, h, primary, amber)
        p.restore()

        # 4. Front-layer HUD Telemetry Arcs (closer parallax than Joe)
        p.save()
        p.translate(cx + self._cursor_x * w * 0.040, h * 0.48 + self._cursor_y * h * 0.026)
        p.rotate(-self._hud_angle * 1.4)
        arc_r = min(w, h) * 0.42
        arc_color = amber if self._mood is HologramMood.WORKING else primary
        p.setPen(
            QPen(
                QColor(arc_color.red(), arc_color.green(), arc_color.blue(), 155 if self._hovered else 90),
                1.8,
            )
        )
        p.drawArc(QRectF(-arc_r, -arc_r, arc_r * 2, arc_r * 2), 25 * 16, 60 * 16)
        p.drawArc(QRectF(-arc_r, -arc_r, arc_r * 2, arc_r * 2), 205 * 16, 60 * 16)
        p.restore()

        # 5. Interactive Click-Ripple Shockwaves
        for rip in self._ripples:
            p.save()
            rip_alpha = max(0.0, (1.0 - rip.progress) * 0.85 * alpha_master)
            rip_r = max(6.0, rip.progress * min(w, h) * 0.42)
            p.setPen(QPen(QColor(255, 59, 78, int(255 * rip_alpha)), 2.0 * (1.0 - rip.progress * 0.6)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(rip.x * w, rip.y * h), rip_r, rip_r)
            p.restore()

        # 6. Interactive Hover Biometric Reticle & Live Telemetry Tag
        if self._hover_alpha > 0.04:
            p.save()
            p.setOpacity(alpha_master * self._hover_alpha)
            m = w * 0.06
            b_len = w * 0.075
            p.setPen(QPen(QColor("#ff3b4e"), 1.6))
            for bx, by, sx, sy in (
                (m, m, 1, 1),
                (w - m, m, -1, 1),
                (m, h - m, 1, -1),
                (w - m, h - m, -1, -1),
            ):
                p.drawLine(QPointF(bx, by), QPointF(bx + sx * b_len, by))
                p.drawLine(QPointF(bx, by), QPointF(bx, by + sy * b_len))
            label = _MOOD_LABELS.get(self._mood, "JOE // ONLINE")
            p.setFont(QFont("Consolas", max(7, int(w * 0.036)), QFont.Weight.Bold))
            p.setPen(QColor("#f5f2f4"))
            p.drawText(QRectF(0, m - 2, w, 16), Qt.AlignmentFlag.AlignHCenter, label)
            p.restore()

        # 7. Materialization scan-beam (during WAKING wipe)
        if self._materialize_dir > 0 and self._materialize < 0.99:
            beam_y = h * (0.90 - 0.78 * self._materialize)
            beam_grad = QLinearGradient(0, beam_y - 6, 0, beam_y + 6)
            beam_grad.setColorAt(0.0, QColor(primary.red(), primary.green(), primary.blue(), 0))
            beam_grad.setColorAt(0.5, QColor(255, 235, 238, 225))
            beam_grad.setColorAt(1.0, QColor(primary.red(), primary.green(), primary.blue(), 0))
            p.fillRect(QRectF(w * 0.10, beam_y - 6, w * 0.80, 12), beam_grad)

        # 8. Speaking Voice Waveform Arc
        if self._speaking and self._smooth_speech > 0.04:
            p.save()
            p.setPen(QPen(QColor(primary.red(), primary.green(), primary.blue(), 210), 1.8))
            bars = 16
            bar_span = w * 0.46
            start_x = cx - bar_span * 0.5
            for i in range(bars):
                bx = start_x + (i / max(1, bars - 1)) * bar_span
                amp = self._smooth_speech * (0.4 + 0.6 * abs(math.sin(self._phase * 3.8 + i * 0.65)))
                bh = max(2.0, amp * h * 0.065)
                p.drawLine(QPointF(bx, base_y - 8 - bh), QPointF(bx, base_y - 8 + bh * 0.3))
            p.restore()

        # 9. Subtle scanlines & floating forensic particles
        if self._config.hologram.scanlines:
            p.setPen(QPen(QColor(primary.red(), primary.green(), primary.blue(), 18), 1.0))
            y_line = self._scan_offset
            while y_line < h:
                p.drawLine(QPointF(0, y_line), QPointF(w, y_line))
                y_line += 6.0

        if self._config.hologram.particles:
            font = QFont("Consolas", max(7, int(w * 0.032)))
            p.setFont(font)
            for pt in self._particles:
                px, py = pt.x * w, pt.y * h
                c = QColor(primary if pt.is_mote else amber)
                c.setAlphaF(pt.alpha * alpha_master)
                p.setPen(c)
                if self._mood is HologramMood.WORKING and not pt.is_mote:
                    p.drawText(QPointF(px, py), pt.glyph)
                else:
                    p.setBrush(c)
                    p.drawEllipse(QPointF(px, py), pt.r, pt.r)

        p.end()

    def _draw_photo_joe(
        self,
        p: QPainter,
        primary: QColor,
        alpha_master: float,
        is_err: bool,
    ) -> None:
        """Render photorealistic Joe with expression, lip-sync, catchlights, and glitch FX."""
        self._rebuild_scaled_pixmaps()
        base_pm = self._scaled_pixmaps.get("idle")
        if base_pm is None:
            return

        dpr = max(1.0, float(base_pm.devicePixelRatio()))
        pw = base_pm.width() / dpr
        ph = base_pm.height() / dpr
        top_left = QPointF(-pw * 0.5, -ph * 0.48)

        # RGB Chromatic Aberration ghosts on glitch/error/wake
        if self._glitch_ticks > 0 or is_err:
            shift = (4.5 if is_err else 2.8) * self._config.hologram.glitch_intensity
            p.save()
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            if self._ghost_crimson is not None:
                p.setOpacity(alpha_master * (0.60 if is_err else 0.44))
                p.drawPixmap(top_left + QPointF(-shift, 0.0), self._ghost_crimson)
            if is_err and self._ghost_white is not None:
                p.setOpacity(alpha_master * 0.35)
                p.drawPixmap(top_left + QPointF(shift, 0.0), self._ghost_white)
            elif self._ghost_dark_rose is not None:
                p.setOpacity(alpha_master * 0.42)
                p.drawPixmap(top_left + QPointF(shift, 0.0), self._ghost_dark_rose)
            p.restore()

        # Clip from bottom-up during materialization
        if self._materialize_dir > 0 and self._materialize < 0.99:
            clip_top = top_left.y() + ph * (1.0 - self._materialize)
            p.setClipRect(QRectF(top_left.x() - 10, clip_top, pw + 20, ph + 10))

        # Base expression pose (or smooth crossfade)
        expr_pm = self._scaled_pixmaps.get(self._active_expr, base_pm)
        p.drawPixmap(top_left, expr_pm)
        effective_target = "smirk" if self._click_smirk_timer > 0.0 and not self._speaking else self._target_expr
        if self._expr_blend > 0.01 and effective_target != self._active_expr:
            target_pm = self._scaled_pixmaps.get(effective_target, base_pm)
            p.save()
            p.setOpacity(alpha_master * self._expr_blend)
            p.drawPixmap(top_left, target_pm)
            p.restore()

        # Lip-sync mouth crossfade
        if self._speaking and self._config.hologram.lip_sync:
            prev_pm = self._scaled_pixmaps.get(f"speaking_{self._prev_mouth_shape}")
            cur_pm = self._scaled_pixmaps.get(f"speaking_{self._mouth_shape}")
            if prev_pm is not None and self._mouth_blend < 0.99:
                p.save()
                p.setOpacity(alpha_master * (1.0 - self._mouth_blend))
                p.drawPixmap(top_left, prev_pm)
                p.restore()
            if cur_pm is not None:
                p.save()
                p.setOpacity(alpha_master * self._mouth_blend)
                p.drawPixmap(top_left, cur_pm)
                p.restore()

        # Natural blink overlay
        blink_w = self._blink_weight()
        if blink_w > 0.02:
            blink_pm = self._scaled_pixmaps.get("blink")
            if blink_pm is not None:
                p.save()
                p.setOpacity(alpha_master * blink_w)
                p.drawPixmap(top_left, blink_pm)
                p.restore()
        elif self._config.hologram.cursor_tracking:
            # Subtle realistic corneal catchlights (warm-white + faint crimson rim)
            gaze_x = (self._cursor_x * 0.55 + self._glance_x * 0.25 + self._saccade_x * 0.20) * (pw * 0.007)
            gaze_y = (self._cursor_y * 0.65 + self._saccade_y * 0.35) * (ph * 0.005)
            p.save()
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            p.setPen(Qt.PenStyle.NoPen)
            r_glint = max(0.9, pw * 0.0045)
            for eye_key in ("left_eye", "right_eye"):
                raw_lm = self._landmarks.get(eye_key)
                if isinstance(raw_lm, (list, tuple)) and len(raw_lm) == 2:
                    try:
                        ex_n, ey_n = float(raw_lm[0]), float(raw_lm[1])
                    except (TypeError, ValueError):
                        ex_n, ey_n = 0.5, 0.36
                else:
                    ex_n, ey_n = 0.5, 0.36
                ex = top_left.x() + ex_n * pw + gaze_x
                ey = top_left.y() + ey_n * ph + gaze_y - r_glint * 0.4
                p.setBrush(QColor(primary.red(), primary.green(), primary.blue(), int(70 * alpha_master)))
                p.drawEllipse(QPointF(ex, ey), r_glint * 1.6, r_glint * 1.6)
                p.setBrush(QColor(255, 240, 242, int(135 * alpha_master)))
                p.drawEllipse(QPointF(ex, ey), r_glint, r_glint)
            p.restore()

        # Audio-reactive crimson rim bounce while speaking or on success pulse
        rim_boost = max(self._success_pulse * 0.7, self._smooth_speech * 0.55 if self._speaking else 0.0)
        if rim_boost > 0.05:
            p.save()
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            glow = QRadialGradient(0.0, ph * 0.15, pw * 0.55)
            glow.setColorAt(0.0, QColor(255, 42, 60, int(42 * rim_boost)))
            glow.setColorAt(1.0, QColor(255, 42, 60, 0))
            p.fillRect(QRectF(top_left.x(), top_left.y(), pw, ph), glow)
            p.restore()

    def _draw_fallback_figure(
        self,
        p: QPainter,
        w: float,
        h: float,
        primary: QColor,
        amber: QColor,
    ) -> None:
        """Minimal procedural fallback used only when assets/hologram/ is absent."""
        s = min(w, h) * 0.38
        p.setBrush(QColor(18, 12, 16, 220))
        p.setPen(QPen(primary, 2.0))
        coat = QPainterPath()
        coat.moveTo(-s * 0.90, s * 1.02)
        coat.quadTo(-s * 0.80, s * 0.54, -s * 0.30, s * 0.40)
        coat.lineTo(s * 0.30, s * 0.40)
        coat.quadTo(s * 0.80, s * 0.54, s * 0.90, s * 1.02)
        coat.closeSubpath()
        p.drawPath(coat)
        p.drawEllipse(QRectF(-s * 0.34, -s * 0.72, s * 0.68, s * 0.96))
        p.setBrush(amber if self._mood is HologramMood.WORKING else primary)
        p.setPen(Qt.PenStyle.NoPen)
        for ex in (-s * 0.14, s * 0.14):
            p.drawEllipse(QPointF(ex, -s * 0.24), s * 0.03, s * 0.03)
