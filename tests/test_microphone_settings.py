"""Dashboard microphone selection and persistent settings."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from joe.core.config import AudioSettings, Config, load_config
from joe.core.history_db import HistoryDB
from joe.core.memory import MemoryStore
from joe.ui.dashboard import DashboardWindow
from joe.voice.speech import InputDevice, resolve_device


class MicrophoneSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_stable_device_identity_and_missing_device_fallback(self) -> None:
        devices = [InputDevice(5, "USB Mic", 1, 48000, "Windows WASAPI")]
        with mock.patch("joe.voice.speech.list_input_devices", return_value=devices):
            self.assertEqual(resolve_device("Windows WASAPI|USB Mic"), 5)
            self.assertEqual(resolve_device(5), 5)
            self.assertIsNone(resolve_device("Windows WASAPI|Unplugged Mic"))

    def test_dashboard_saves_mic_choice_and_tuning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text("{}", encoding="utf-8")
            cfg = Config(root=root, audio=AudioSettings(input_device=None))
            devices = [InputDevice(5, "USB Mic", 1, 48000, "Windows WASAPI")]
            with mock.patch("joe.ui.dashboard.list_input_devices", return_value=devices):
                dash = DashboardWindow(HistoryDB(root / "joe.db"), MemoryStore(root / "memory.json"), config=cfg)
            dash._set_mic_device.setCurrentIndex(1)
            self.assertTrue(dash._reduce_noise.isChecked())
            dash._reduce_noise.setChecked(False)
            dash._set_mic_gain.setValue(12.0)
            dash._set_mic_floor.setValue(0.003)
            dash._set_mic_silence.setValue(1.2)
            dash._set_wake_sensitivity.setValue(0.7)
            with mock.patch("joe.ui.dashboard.QMessageBox.information"):
                dash._save_settings()
            saved = json.loads((root / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["audio"]["input_device"], "Windows WASAPI|USB Mic")
            self.assertEqual(saved["audio"]["max_gain"], 12.0)
            self.assertFalse(load_config(root).audio.noise_reduction)
            self.assertEqual(saved["audio"]["vad_floor"], 0.003)
            self.assertEqual(saved["audio"]["silence_end_seconds"], 1.2)
            self.assertEqual(saved["wake_word"]["sensitivity"], 0.7)
            dash.close()


if __name__ == "__main__":
    unittest.main()
