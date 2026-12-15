import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from joe.core.config import DEFAULT_STT_PHRASES, Config, LlmSettings, SttSettings
from joe.voice.cloud_stt import GroqTranscriber, is_hint_echo, is_whisper_hallucination


class RecognitionTests(unittest.TestCase):
    def test_conversation_and_prompt_echo(self):
        for phrase in (
            "Hello",
            "Okay",
            "Bye",
            "Thank you!",
            "Joe stop",
            "Open dashboard Joe",
            "ٹھیک ہے",
            "ठीक है",
        ):
            self.assertFalse(is_hint_echo(phrase, DEFAULT_STT_PHRASES), phrase)
            self.assertFalse(is_whisper_hallucination(phrase), phrase)
        self.assertFalse(is_hint_echo("open code editor", ("open code", "code editor")))
        self.assertFalse(is_hint_echo("desktop setup", ("top", "set")))
        self.assertTrue(is_hint_echo("Hey Joe!", DEFAULT_STT_PHRASES))
        self.assertTrue(is_hint_echo("open karo", ("open karo",)))
        self.assertTrue(is_hint_echo("Volume up, open Discord", DEFAULT_STT_PHRASES))
        self.assertTrue(is_hint_echo("open discord open discord", DEFAULT_STT_PHRASES))
        self.assertTrue(is_whisper_hallucination("Thank you for watching!"))

    def test_preserve_script_and_single_request(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"GROQ_API_KEY": "fixture"}),
        ):
            for hint, script, consent, provider in (
                ("auto", "کروم کھولو", False, "gemini"),
                ("hi", "क्रोम खोलो", False, "gemini"),
                ("ur", "کروم کھولو", True, "ollama"),
                ("ur", "کروم کھولو", True, "gemini"),
            ):
                cfg = Config(
                    root=Path(tmp),
                    llm=LlmSettings(provider=provider),
                    stt=SttSettings(language_hint=hint, romanize_with_gemini=consent),
                )
                stt = GroqTranscriber(cfg)
                with (
                    patch.object(stt, "_post", return_value=(200, script)) as post,
                    patch(
                        "joe.voice.cloud_stt._romanize", return_value="Chrome kholo"
                    ) as roman,
                ):
                    result = stt.transcribe(np.full(3200, 1500, dtype=np.int16), 16000)
                post.assert_called_once()
                self.assertEqual(
                    post.call_args.kwargs["language"], None if hint == "auto" else hint
                )
                allowed = consent and provider == "gemini"
                self.assertEqual(roman.called, allowed)
                self.assertEqual(result.text, "Chrome kholo" if allowed else script)

    def test_malformed_response_never_becomes_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            stt = GroqTranscriber(Config(root=Path(tmp)))
            path = Path(tmp) / "clip.wav"
            path.touch()
            with patch.object(stt._session, "post") as post:
                post.return_value.status_code = 200
                for value in (None, [], {"text": None}, {"text": ["open"]}):
                    post.return_value.json.return_value = value
                    self.assertEqual(stt._post(path, "test"), (200, None))
