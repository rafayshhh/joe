"""Provider selection must not silently spend a different provider's quota."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from joe.core.brain import JoeBrain
from joe.core.config import Config, LlmSettings


class ProviderRoutingTests(unittest.TestCase):
    def test_image_never_changes_provider_implicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            brain = JoeBrain(Config(root=Path(tmp), llm=LlmSettings(provider="groq")))
            with (
                mock.patch("joe.core.brain.call_provider") as call,
                mock.patch.object(brain, "_request") as request,
            ):
                response = brain.respond("describe this", image_bytes=b"fixture", skip_memory=True)
                self.assertEqual(response.source, "capability")
                call.assert_not_called()
                request.assert_not_called()

    def test_no_gemini_keys_with_explicit_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            brain = JoeBrain(Config(root=Path(tmp), llm=LlmSettings(fallback_providers=("groq",))))
            with (
                mock.patch.dict("os.environ", {}, clear=True),
                mock.patch("joe.core.brain.call_provider", return_value='{"action":"chat","reply":"Hi"}'),
            ):
                self.assertEqual(brain.respond("Good morning", skip_memory=True).source, "groq")

    def test_non_gemini_primary_skips_gemini_and_retries_another_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(
                root=Path(tmp),
                llm=LlmSettings(
                    provider="anthropic",
                    model="claude-3-5-haiku-latest",
                    fallback_providers=("anthropic", "groq"),
                ),
            )
            brain = JoeBrain(config)
            raw = '{"action":"chat","target":"","reply":"Ready to help."}'
            with (
                mock.patch("joe.core.brain.call_provider", side_effect=["", raw]) as provider,
                mock.patch.object(brain, "_ensure_client") as gemini,
                mock.patch.object(brain, "_request") as gemini_request,
            ):
                response = brain.respond("Can you help me?", skip_memory=True)
            self.assertEqual(response.source, "groq")
            self.assertEqual([call.args[0] for call in provider.call_args_list], ["anthropic", "groq"])
            gemini.assert_not_called()
            gemini_request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
