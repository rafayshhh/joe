import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from joe.avatar.motion import Mode
from joe.avatar.pixel import PixelSurface
from joe.avatar.widget import PortraitWidget
from joe.core.config import Config
from joe.core.state import State
from joe.ui.window import JoeWindow


class WindowTests(unittest.TestCase):
    def test_pixel_window(self):
        app = QApplication.instance() or QApplication([])
        with patch.dict(os.environ, {"JOE_RENDERER": "pixel"}):
            window = JoeWindow(Config())
        window.show()
        app.processEvents()
        widget = window._hologram
        self.assertIsInstance(widget.surface, PixelSurface)
        self.assertEqual(window.grab().toImage().pixelColor(0, 0).alpha(), 0)
        window.show_state(State.SPEAKING)
        widget.set_articulation((0.8, 0.0, 0.0, 0.0))
        self.assertGreater(widget.mouth[0], 0)
        window.set_speaking(False)
        self.assertFalse(any(widget.mouth))
        window.hide()
        self.assertFalse(widget.timer.isActive())
        window.close()

    def test_studio_persistence_and_validation(self):
        from joe.ui.studio import HologramStudio

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config(root=root)
            pack = Path(__file__).resolve().parents[1] / "assets/pixel"
            shutil.copytree(pack, root / "assets/pixel")
            cfg.config_path.write_text('{"custom": 12, "hologram": {"other": 7}}')
            studio = HologramStudio(cfg)
            studio.show()
            app.processEvents()
            self.assertTrue(studio.preview.timer.isActive())
            studio.side.setValue(360)
            studio.tracking.setChecked(False)
            studio.apply.click()
            data = json.loads(cfg.config_path.read_text())
            self.assertEqual(data["custom"], 12)
            self.assertEqual(data["sprite_size"], 360)
            self.assertEqual(data["hologram"]["other"], 7)
            self.assertFalse(data["hologram"]["cursor_tracking"])
            studio.avatar.setCurrentIndex(1)
            self.assertFalse(studio.apply.isEnabled())
            self.assertFalse(studio.play.isEnabled())
            studio.avatar.setCurrentIndex(0)
            cfg.config_path.write_text("broken")
            studio.apply.click()
            self.assertEqual(cfg.config_path.read_text(), "broken")
            studio.hide()
            self.assertFalse(studio.preview.timer.isActive())
            self.assertFalse(studio.timer.isActive())
            studio.close()

    def test_production_window(self):
        app = QApplication.instance() or QApplication([])
        with patch.dict(os.environ, {"JOE_RENDERER": "portrait"}):
            window = JoeWindow(Config())
        widget = window._hologram
        self.assertIsInstance(widget, PortraitWidget)
        window.show()
        window.show_state(State.SPEAKING)
        app.processEvents()
        self.assertTrue(widget.timer.isActive())
        widget.set_articulation((0.7, 0.5, 0.0, 0.0))
        self.assertFalse(window.grab().isNull())
        widget.set_state(State.LISTENING)
        self.assertEqual(widget.motion.mode, Mode.INTERRUPTED)
        self.assertFalse(any(widget.mouth))
        window.hide()
        self.assertFalse(widget.timer.isActive())
        window.close()
