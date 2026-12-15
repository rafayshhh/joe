"""Unit tests for audio-driven lip sync and synced DialoguePanel word streaming."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from joe.audio.voice_out import _compute_pcm_envelope
from joe.core.config import load_config
from joe.ui.dialogue import DialoguePanel
from joe.ui.hologram import HologramRenderer

_APP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _APP
    app = QApplication.instance()
    if app is None:
        _APP = QApplication([])
        app = _APP
    return app


def _synthetic_pcm(sample_rate: int = 24000) -> bytes:
    """Build synthetic PCM: silence -> low-band 'o' -> mid-band 'wide' -> silence."""
    sil = np.zeros(int(sample_rate * 0.12), dtype=np.float32)

    t_low = np.linspace(0.0, 0.20, int(sample_rate * 0.20), endpoint=False, dtype=np.float32)
    low_vowel = 0.55 * np.sin(2.0 * np.pi * 320.0 * t_low)

    t_mid = np.linspace(0.0, 0.20, int(sample_rate * 0.20), endpoint=False, dtype=np.float32)
    mid_vowel = 0.90 * np.sin(2.0 * np.pi * 1150.0 * t_mid)

    wave_f = np.concatenate([sil, low_vowel, mid_vowel, sil])
    pcm_i16 = np.clip(wave_f * 32767.0, -32768, 32767).astype(np.int16)
    return pcm_i16.tobytes()


class LipSyncTests(unittest.TestCase):
    def test_synthetic_envelope_and_mouth_transitions(self) -> None:
        _ensure_qapp()
        pcm = _synthetic_pcm(24000)
        env = _compute_pcm_envelope(pcm, sample_rate=24000, fps=75)
        self.assertGreaterEqual(len(env), 40)

        shapes = [s for _lvl, s in env]
        self.assertEqual(shapes[0], "closed")
        self.assertEqual(shapes[-1], "closed")
        self.assertIn("o", shapes)
        self.assertIn("wide", shapes)

        cfg = load_config(Path(__file__).resolve().parents[1])
        renderer = HologramRenderer(cfg)
        renderer.set_speaking(True)
        renderer.set_speech_frame(0.85, "wide")
        self.assertEqual(renderer._mouth_shape, "wide")
        self.assertEqual(renderer._mouth_shape, "wide")

        # Interruption must immediately reset mouth to closed/neutral
        renderer.set_speaking(False)
        self.assertEqual(renderer._mouth_shape, "closed")
        self.assertEqual(renderer._mouth_shape, "closed")
        self.assertEqual(renderer._speech_level, 0.0)

    def test_dialogue_panel_audio_synced_word_streaming(self) -> None:
        _ensure_qapp()
        panel = DialoguePanel()
        panel.show_message("Hello there, I am right here with you.", status="with you", audio_synced=True)
        # Starts with first word only
        self.assertEqual(panel._text.text(), "Hello")
        panel.sync_audio_progress(500, 1000)
        self.assertIn("I", panel._text.text())
        self.assertNotIn("you.", panel._text.text())
        panel.finish_audio_sync()
        self.assertEqual(panel._text.text(), "Hello there, I am right here with you.")
        panel.hide()


if __name__ == "__main__":
    unittest.main()
