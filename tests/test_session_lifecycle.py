import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from joe.actions.base import ActionContext
from joe.actions.browser_agent import BrowserSession
from joe.actions.delete_file import send_to_recycle_bin
from joe.actions.file_ops import run_convert_file
from joe.core.config import Config


class LifecycleTests(unittest.TestCase):
    def test_one_owner_reuses_browser_until_shutdown(self):
        session = BrowserSession()
        session.driver = Mock()
        browser = session.driver.chromium.launch.return_value
        page = browser.new_page.return_value
        page.is_closed.return_value = False
        page.goto.return_value.status = 200
        try:
            self.assertTrue(session.open("open example.com").ok)
            self.assertTrue(session.open("open example.org").ok)
            session.driver.chromium.launch.assert_called_once()
            browser.new_page.assert_called_once()
            browser.close.assert_not_called()
            page.locator.return_value.first.count.return_value = 0
            self.assertFalse(session.open("search for chess").ok)
        finally:
            session.shutdown()
        browser.close.assert_called_once()
        session.driver.stop.assert_called_once()

    def test_conversion_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sample.txt"
            source.write_text("source")
            existing = source.with_suffix(".md")
            existing.write_text("keep")
            with patch("joe.actions.file_ops.resolve_target_file", return_value=source):
                result = run_convert_file(
                    "sample.txt to md", ActionContext(Config(root=root))
                )
            self.assertTrue(result.ok, result.message)
            self.assertEqual(existing.read_text(), "keep")
            self.assertFalse(send_to_recycle_bin(root))
            self.assertTrue(source.exists())
