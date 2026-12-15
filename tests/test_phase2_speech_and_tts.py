"""Phase 2 tests: STT hints/VAD, fuzzy command confirmation, speech cleaning, and TTS speed."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from joe.audio.voice_out import clean_for_speech, edge_rate_for_speed
from joe.core.brain import JoeBrain
from joe.core.config import Config, LlmSettings, SttSettings, load_config
from joe.core.parser import fuzzy_correct_command
from joe.voice.cloud_stt import GroqTranscriber


class Phase2SpeechAndTtsTests(unittest.TestCase):
    def test_config_defaults_have_stt_hints_vad_and_tts_speed(self) -> None:
        cfg = load_config(Path("nonexistent_config_for_test.json"))
        self.assertEqual(cfg.stt.language_hint, "en")
        self.assertIn("Joe", cfg.stt.prompt_phrases)
        self.assertIn("Joe stop", cfg.stt.prompt_phrases)
        self.assertAlmostEqual(cfg.tts.speed, 1.15, places=2)
        self.assertGreaterEqual(cfg.audio.pre_roll_seconds, 0.5)
        self.assertGreaterEqual(cfg.audio.silence_end_seconds, 1.5)

    def test_groq_stt_passes_language_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), stt=SttSettings(language_hint="en", silence_peak=0.001))
            stt = GroqTranscriber(cfg)
            audio = (np.ones(1600, dtype=np.int16) * 2000)
            with (
                mock.patch.dict("os.environ", {"GROQ_API_KEY": "gsk_test_123"}),
                mock.patch.object(stt, "_post", return_value=(200, "open Chrome")) as post_mock,
            ):
                res = stt.transcribe(audio, 16000)
            self.assertEqual(res.text, "open Chrome")
            post_mock.assert_called_once()
            self.assertEqual(post_mock.call_args.kwargs.get("language"), "en")

    def test_fuzzy_post_correction_and_confirmation(self) -> None:
        # Medium/low confidence typo -> asks confirmation instead of guessing
        repaired, confirm_q, candidate = fuzzy_correct_command(
            "open crome", app_names=["chrome", "spotify", "discord"]
        )
        # "crome" vs "chrome" -> WRatio ~ 91 (high confidence repair) or lower -> check both paths
        if repaired is not None:
            self.assertEqual(repaired.action, "open_app")
            self.assertEqual(repaired.argument, "chrome")
        else:
            self.assertIsNotNone(confirm_q)
            self.assertIn("Chrome", confirm_q or "")
            self.assertIsNotNone(candidate)

        # Clearly ambiguous typo ("open chrmx") -> asks confirmation
        repaired2, confirm_q2, candidate2 = fuzzy_correct_command(
            "open chrmx", app_names=["chrome", "spotify", "discord"]
        )
        self.assertIsNone(repaired2)
        self.assertEqual(confirm_q2, "Did you say open Chrome?")
        self.assertIsNotNone(candidate2)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                root=Path(tmp),
                llm=LlmSettings(enabled=False),
                app_paths={"chrome": "chrome.exe"},
            )
            brain = JoeBrain(cfg)
            r1 = brain.respond("open chrmx", input_mode="voice")
            self.assertEqual(r1.action, "chat")
            self.assertTrue(r1.clarifying_needed)
            self.assertIn("Did you say open Chrome?", r1.reply)

            r2 = brain.respond("yes", input_mode="voice")
            self.assertEqual(r2.action, "open_app")
            self.assertEqual(r2.argument, "chrome")

    def test_clean_for_speech_strips_markdown_emojis_and_stage_directions(self) -> None:
        raw = (
            "### Hey Sam 😊 *smiles warmly* (chuckles) [sighs] "
            "Check [this link](https://example.com) and `main.py`! 🚀"
        )
        cleaned = clean_for_speech(raw)
        self.assertNotIn("😊", cleaned)
        self.assertNotIn("🚀", cleaned)
        self.assertNotIn("smiles", cleaned)
        self.assertNotIn("chuckles", cleaned)
        self.assertNotIn("sighs", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertIn("Hey Sam", cleaned)
        self.assertIn("this link", cleaned)
        self.assertIn("main.py", cleaned)

    def test_edge_rate_for_speed_default_is_plus_10_percent(self) -> None:
        self.assertEqual(edge_rate_for_speed(1.15, "warm"), "+10%")
        self.assertEqual(edge_rate_for_speed(1.0, "warm"), "+0%")


if __name__ == "__main__":
    unittest.main()
