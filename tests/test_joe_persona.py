"""Tests for Joe persona, zero relationship/Joi baggage, and anti-repetition."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from joe.core.brain import SYSTEM_INSTRUCTION, JoeBrain, has_high_ngram_overlap
from joe.core.config import Config, LlmSettings


class JoePersonaTests(unittest.TestCase):
    def test_joe_persona_and_no_relationship_or_joi_baggage(self) -> None:
        lower = SYSTEM_INSTRUCTION.lower()
        self.assertIn("ai desktop companion", lower)
        self.assertNotIn("goldberg", lower)
        self.assertIn("digital forensics", lower)
        self.assertNotIn("train_situations", lower)
        self.assertNotIn("blade runner", lower)
        self.assertNotIn("minecraft", lower)

    def test_coding_and_forensic_chat_never_mentions_love_or_breakups(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), llm=LlmSettings(enabled=False))
            brain = JoeBrain(cfg)
            for prompt in (
                "How do I inspect a suspicious PE header?",
                "My Python script is hanging on a lock.",
                "Let's check the network connections.",
            ):
                resp = brain.respond(prompt, input_mode="voice")
                low = resp.reply.lower()
                for forbidden in ("breakup", "heartbreak", "lonely", "ex ", "romance"):
                    self.assertNotIn(forbidden, low)

    def test_ten_similar_prompts_have_unique_openings_and_ngram_guard(self) -> None:
        self.assertTrue(
            has_high_ngram_overlap(
                "Hey there, what are you working on today?",
                ["Hey there, what are you working on tonight?"],
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), llm=LlmSettings(enabled=False))
            brain = JoeBrain(cfg)
            openings: list[str] = []
            for i in range(10):
                resp = brain.respond(f"What do you think about forensic log {i}?", input_mode="voice")
                words = resp.reply.lower().split()
                openings.append(" ".join(words[:3]) if len(words) >= 3 else resp.reply.lower())
            self.assertEqual(len(set(openings)), 10, f"Repeated openings: {openings}")


if __name__ == "__main__":
    unittest.main()
