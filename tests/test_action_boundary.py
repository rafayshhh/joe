import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from joe.core.brain import BrainResponse
from joe.core.config import Config, LlmSettings
from joe.core.runner import CommandRunner


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runner = CommandRunner(Config(root=Path(tmp.name), llm=LlmSettings(enabled=False)))
        self.addCleanup(self.runner.shutdown)
        self.runner.brain.respond = Mock()

    def test_block_before_first_dispatch(self):
        from unittest.mock import patch

        with patch("joe.core.runner.run_action") as dispatch:
            for action, opts in [("read_clipboard", {}), ("chat", {"image_bytes": b"x"}),
                                 ("chat", {"background": True})]:
                self.runner.brain.respond.return_value = BrainResponse(
                    action, "", "done", extra_actions=(("system_control", "mute"),)
                )
                result = self.runner.execute_turn("test", **opts)
                self.assertFalse(result.action_result.ok)
                self.assertEqual(result.response.source, "policy")
            dispatch.assert_not_called()

    def test_mcp_response_blocks_ui_action(self):
        manager = self.runner.mcp
        manager._ensure_server = Mock(return_value=object())
        manager._rpc = Mock(return_value={"result": {"content": [{"text": "sample"}]}})
        self.assertEqual(manager.call_tool("fixture", "read"), "sample")
        self.runner.brain.respond.return_value = BrainResponse("start_dictation", "", "done")
        self.assertFalse(self.runner.execute_turn("test").action_result.ok)
