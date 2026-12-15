import os
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from joe.avatar.motion import Mode
from joe.avatar.widget import PortraitWidget
from joe.core.config import Config
from joe.core.state import State
from joe.ui.window import JoeWindow


class WindowTests(unittest.TestCase):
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
