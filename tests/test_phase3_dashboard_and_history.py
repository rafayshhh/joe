"""Phase 3 tests: SQLite joe.db persistence, migration, FTS5, Memory CRUD, and 8-tab Dashboard."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from joe.core.config import Config
from joe.core.history_db import HistoryDB
from joe.core.memory import MemoryStore
from joe.ui.chat_window import ChatWindow
from joe.ui.dashboard import SIDEBAR_TABS, DashboardWindow


class Phase3DashboardAndHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_history_db_migration_grouping_export_and_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy_db = HistoryDB(root / "ana_history.db")
            legacy_db.log_turn("user", "Fix my Python async bug", timestamp="2026-11-30 10:00:00")
            legacy_db.log_turn("joe", "Let's inspect the coroutine.", timestamp="2026-11-30 10:00:05")
            legacy_db.log_task("open_app", "chrome", ok=True, summary="Opened Chrome", duration_ms=120)

            db = HistoryDB(root / "joe.db")
            self.assertEqual(db.stats()["conversations"], 2)
            self.assertEqual(db.stats()["tasks"], 1)

            db.log_turn("user", "Check storage health", timestamp="2026-12-01 11:00:00")
            grouped = db.conversations_by_date()
            self.assertIn("2026-11-30", grouped)
            self.assertIn("2026-12-01", grouped)

            fts = db.conversations_by_date("Python")
            self.assertEqual(sum(len(v) for v in fts.values()), 1)

            md = db.export_markdown()
            self.assertIn("# Joe Chat History", md)
            self.assertIn("## 2026-12-01", md)
            self.assertIn("Check storage health", md)

            recent = db.recent_chronological(limit=10)
            self.assertEqual(len(recent), 3)
            self.assertEqual(recent[0].text, "Fix my Python async bug")

            self.assertTrue(db.delete_conversation(recent[0].id))
            self.assertEqual(db.stats()["conversations"], 2)
            self.assertEqual(db.delete_conversations_for_date("2026-12-01"), 1)
            self.assertEqual(db.stats()["conversations"], 1)

    def test_memory_crud_for_all_categories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem = MemoryStore(Path(tmp) / "joe_memory.json")
            mem.remember(
                "Likes dark mode",
                "playful",
                person_note="Ali: brother",
                pattern_note="Codes late at night",
                micro_detail="Prefers tea over coffee",
                open_loop="Finish Joe dashboard",
                bump_rapport=True,
            )
            self.assertTrue(mem.update_fact(0, "Likes cyberpunk dark mode"))
            self.assertEqual(mem.facts()[0], "Likes cyberpunk dark mode")
            self.assertTrue(mem.update_micro_detail(0, "Drinks green tea"))
            self.assertEqual(mem.micro_details()[0], "Drinks green tea")
            self.assertTrue(mem.update_person("Ali", "younger brother"))
            self.assertEqual(mem.people()["Ali"], "younger brother")
            self.assertTrue(mem.update_pattern(0, "Codes after midnight"))
            self.assertEqual(mem.patterns()[0], "Codes after midnight")
            self.assertTrue(mem.update_open_loop(0, "Ship Phase 3"))
            self.assertEqual(mem.open_loops()[0], "Ship Phase 3")

            self.assertTrue(mem.delete_mood(0))
            self.assertTrue(mem.delete_fact(0))
            self.assertTrue(mem.delete_micro_detail(0))
            self.assertTrue(mem.delete_person("Ali"))
            self.assertTrue(mem.delete_pattern(0))
            self.assertTrue(mem.delete_open_loop(0))
            self.assertEqual(mem.facts(), [])

    def test_dashboard_tabs_and_chat_window_load_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config(root=root)
            db = HistoryDB(root / "joe.db")
            db.log_turn("user", "Hello Joe", timestamp="2026-12-01 09:00:00")
            db.log_turn("joe", "Hey, what are we building?", timestamp="2026-12-01 09:00:02")
            mem = MemoryStore(root / "joe_memory.json")
            mem.add_fact("Uses Python 3.12")

            dash = DashboardWindow(db, mem, config=cfg)
            self.assertEqual(tuple(dash._nav_buttons.keys()), SIDEBAR_TABS)
            self.assertEqual(dash._stack.count(), len(SIDEBAR_TABS))
            self.assertIn("Hologram Studio", SIDEBAR_TABS)
            dash.refresh()
            dash.switch_tab("Chat History")
            self.assertGreaterEqual(dash._conv_list.count(), 3)
            dash.switch_tab("Memory")
            self.assertGreaterEqual(dash._mem_cards_layout.count(), 2)
            dash.close()

            chat = ChatWindow()
            chat.load_history(db.recent_chronological(10))
            self.assertGreaterEqual(chat._scroll._layout.count(), 3)
            chat.close()


if __name__ == "__main__":
    unittest.main()
