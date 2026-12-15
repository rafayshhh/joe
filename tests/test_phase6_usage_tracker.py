"""Phase 6 tests: SQLite UsageTracker, metadata extraction, quotas, CSV export, and Dashboard tab."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from joe.core.config import Config
from joe.core.history_db import HistoryDB
from joe.core.memory import MemoryStore
from joe.core.usage import UsageTracker, extract_usage_metadata, format_key_label
from joe.ui.dashboard import DashboardWindow


class Phase6UsageTrackerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_usage_tracker_records_gemini_groq_forensics_quotas_and_csv(self) -> None:
        fake_resp = SimpleNamespace(
            usage_metadata=SimpleNamespace(
                prompt_token_count=120,
                candidates_token_count=45,
                thoughts_token_count=10,
                total_token_count=175,
            )
        )
        self.assertEqual(extract_usage_metadata(fake_resp), (120, 45, 10, 175))
        self.assertEqual(format_key_label(2, "AIzaSyABCDEF9999"), "key #2 (...9999)")

        with tempfile.TemporaryDirectory() as tmp:
            tracker = UsageTracker(Path(tmp) / "joe.db", daily_key_limit=5)
            for _ in range(4):
                tracker.record_gemini(
                    feature="chat",
                    action="respond",
                    model="gemini-flash-lite-latest",
                    key_label="key #2 (...9999)",
                    status="ok",
                    latency_ms=210,
                    response=fake_resp,
                )
            tracker.record_gemini(
                feature="forensics",
                action="pe_explain",
                model="gemini-2.5-flash",
                key_label="key #1 (...1111)",
                status="429",
                latency_ms=400,
                prompt_tokens=300,
                output_tokens=100,
                total_tokens=400,
            )
            tracker.record_groq_stt(model="whisper-large-v3-turbo", audio_seconds=4.5, status="ok", latency_ms=320)

            summary = tracker.summary(days=1)
            self.assertEqual(summary["total_tokens"], 1100)
            self.assertEqual(summary["requests"], 6)
            self.assertAlmostEqual(summary["audio_seconds"], 4.5, places=1)
            self.assertEqual(len(summary["forensics"]), 1)
            self.assertEqual(summary["forensics"][0]["action"], "pe_explain")
            self.assertTrue(any("key #2 (...9999)" in w for w in summary["warnings"]))

            report = tracker.format_report(days=1)
            self.assertIn("BY FEATURE", report)
            self.assertIn("FORENSICS TOKEN BREAKDOWN", report)
            self.assertIn("TOP 10 MOST EXPENSIVE REQUESTS", report)

            csv_text = tracker.export_csv()
            self.assertIn("pe_explain", csv_text)
            self.assertIn("whisper-large-v3-turbo", csv_text)

    def test_dashboard_token_usage_tab_renders_report_and_honest_note(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config(root=root)
            db = HistoryDB(root / "joe.db")
            mem = MemoryStore(root / "joe_memory.json")
            tracker = UsageTracker(root / "joe.db")
            tracker.record_gemini(
                feature="chat",
                action="respond",
                model="gemini-flash-lite-latest",
                key_label="key #1 (...1111)",
                prompt_tokens=50,
                output_tokens=20,
                total_tokens=70,
            )

            dash = DashboardWindow(db, mem, config=cfg, usage_tracker=tracker)
            dash.refresh()
            dash.switch_tab("Token Usage")
            self.assertIn("70", dash._usage_text.toPlainText())
            self.assertIn("Antigravity", dash._usage_note.text())
            self.assertIn("aistudio.google.com", dash._usage_note.text())
            dash.close()


if __name__ == "__main__":
    unittest.main()
