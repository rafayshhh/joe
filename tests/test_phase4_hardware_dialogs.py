"""Phase 4 tests: deterministic hardware dialog routing, SMART/admin handling, and Qt dialogs."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from joe.actions.base import ActionContext
from joe.actions.system_specs import (
    HardwareDialogPlan,
    run_storage_health,
    run_temperatures,
)
from joe.actions.system_specs import run as run_sys_specs
from joe.core.brain import JoeBrain
from joe.core.config import Config, LlmSettings
from joe.core.parser import parse
from joe.ui.hardware_dialogs import HardwareDiagnosticDialog


class Phase4HardwareDialogsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_deterministic_parser_routing_for_hardware_synonyms(self) -> None:
        for phrase in ("storage health", "disk health", "ssd health"):
            cmd = parse(phrase)
            self.assertIsNotNone(cmd, phrase)
            self.assertEqual(cmd.action, "storage_health")

        for phrase in ("temperature", "temps", "check temps", "cpu temp"):
            cmd = parse(phrase)
            self.assertIsNotNone(cmd, phrase)
            self.assertEqual(cmd.action, "temperatures")

        for phrase in ("system properties", "system specs", "pc specs"):
            cmd = parse(phrase)
            self.assertIsNotNone(cmd, phrase)
            self.assertEqual(cmd.action, "system_specs")

        # Brain fast-path does not require LLM
        with tempfile.TemporaryDirectory() as tmp:
            brain = JoeBrain(Config(root=Path(tmp), llm=LlmSettings(enabled=True)))
            resp = brain.respond("ssd health")
            self.assertEqual(resp.action, "storage_health")
            self.assertEqual(resp.source, "fast-path")

    def test_storage_health_handles_missing_admin_gracefully_and_renders_dialog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ActionContext(Config(root=Path(tmp)))
            with (
                mock.patch("joe.actions.system_specs._run_ps", return_value=""),
                mock.patch("joe.actions.system_specs.is_admin", return_value=False),
            ):
                res = run_storage_health("", ctx)
            self.assertTrue(res.ok)
            self.assertIsInstance(res.plan, HardwareDialogPlan)
            self.assertEqual(res.plan.kind, "storage")
            self.assertTrue(res.plan.admin_note)

            dlg = HardwareDiagnosticDialog()
            dlg.show_plan(res.plan)
            self.assertFalse(dlg._admin_lbl.isHidden())
            dlg.close()

    def test_temperatures_and_system_properties_dialogs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ActionContext(Config(root=Path(tmp)))
            with (
                mock.patch("joe.actions.system_specs._cpu_temp", return_value="52.0°C"),
                mock.patch("joe.actions.system_specs._gpu_temp", return_value="48°C (RTX)"),
                mock.patch("joe.actions.system_specs.collect_storage_health", return_value={"devices": [{"model": "NVMe0", "temp": "39°C", "status": "green"}], "volumes": [], "admin_note": ""}),
            ):
                t_res = run_temperatures("", ctx)
            self.assertTrue(t_res.ok)
            self.assertIn("52.0°C", t_res.message)
            self.assertIsInstance(t_res.plan, HardwareDialogPlan)

            with mock.patch("joe.actions.system_specs._run_ps", return_value="MockCPU"):
                s_res = run_sys_specs("", ctx)
            self.assertTrue(s_res.ok)
            self.assertIsInstance(s_res.plan, HardwareDialogPlan)
            self.assertEqual(s_res.plan.kind, "system")

            dlg = HardwareDiagnosticDialog()
            dlg.show_plan(t_res.plan)
            dlg.show_plan(s_res.plan)
            dlg.close()


if __name__ == "__main__":
    unittest.main()
