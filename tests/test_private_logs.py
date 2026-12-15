import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from joe.actions import ActionResult
from joe.core.brain import BrainResponse
from joe.core.config import Config, LlmSettings
from joe.core.runner import CommandRunner


class PrivacyTests(unittest.TestCase):
    def test_default_pipeline_omits_argument_and_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(root=Path(tmp), llm=LlmSettings(enabled=False))
            self.assertFalse(config.stt.log_transcripts)
            runner = CommandRunner(config)
            sample = "private-fixture-4932"
            response = BrainResponse("find_files", sample, "Searching")
            with (
                patch.object(runner.brain, "respond", return_value=response),
                patch("joe.core.runner.run_action", return_value=ActionResult(True, sample)),
                self.assertLogs("joe.core.runner", level="INFO") as records,
            ):
                outcome = runner.execute_turn(sample)
            runner.shutdown()
            self.assertTrue(outcome.action_result.ok)
            self.assertNotIn(sample, str(records.output))
