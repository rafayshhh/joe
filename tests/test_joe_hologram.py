"""Tests for the legacy sprite renderer."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import QApplication

from joe.core.config import Config
from joe.core.state import State
from joe.ui.hologram import HologramRenderer, make_joe_tray_icon


class JoeHologramTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _exercise_renderer(self, holo: HologramRenderer) -> None:
        img = QImage(holo.width(), holo.height(), QImage.Format.Format_ARGB32)
        for st in (
            State.SLEEPING,
            State.WAKING,
            State.LISTENING,
            State.WORKING,
            State.SPEAKING,
            State.DONE,
        ):
            holo.set_state(st)
            holo.set_hovered(st is State.LISTENING)
            holo.set_cursor_offset(0.4, -0.2)
            holo.set_speaking(st is State.SPEAKING)
            if st is State.SPEAKING:
                for shape in ("closed", "small", "o", "wide"):
                    holo.set_speech_frame(0.75, shape)
                    holo._tick()
                    img.fill(0)
                    painter = QPainter(img)
                    holo.render(painter)
                    painter.end()
            else:
                holo._tick()
                img.fill(0)
                painter = QPainter(img)
                holo.render(painter)
                painter.end()

        holo.trigger_click_reaction(QPointF(110.0, 95.0))
        holo.trigger_error_glitch()
        holo.trigger_joe_gesture()
        holo.set_dragging(True)
        holo.set_drag_velocity(18.0)
        holo._tick()
        holo.shutdown()
        holo.close()

    def test_legacy_asset_hologram_renders_all_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "assets/hologram"
            folder.mkdir(parents=True)
            (folder / "poses.json").write_text("{}")
            image = QImage(96, 96, QImage.Format.Format_ARGB32)
            image.fill(0xff252525)
            self.assertTrue(image.save(str(folder / "idle.png")))
            holo = HologramRenderer(Config(root=Path(tmp)))
            self.assertTrue(holo.has_photo_assets)
            self._exercise_renderer(holo)

    def test_procedural_fallback_renders_when_assets_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp))
            holo = HologramRenderer(cfg)
            self.assertFalse(holo.has_photo_assets)
            self._exercise_renderer(holo)

            icon = make_joe_tray_icon(32)
            self.assertFalse(icon.isNull())


if __name__ == "__main__":
    unittest.main()
