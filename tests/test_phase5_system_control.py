"""Phase 5 tests: voice computer control, fuzzy matching, timers, and risky-action confirmation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from joe.actions.base import ActionContext
from joe.actions.system_control import (
    RiskyActionPlan,
    TimerPlan,
    execute_risky_action,
    run,
)
from joe.core.config import Config
from joe.core.parser import parse


class Phase5SystemControlTests(unittest.TestCase):
    def test_parser_routes_system_control_commands(self) -> None:
        for phrase in (
            "volume up",
            "set brightness 70",
            "lock screen",
            "minimize window",
            "snap window left",
            "scroll down",
            "set timer 5 minutes",
            "battery status",
            "wifi off",
            "empty recycle bin",
            "shutdown pc",
        ):
            cmd = parse(phrase)
            self.assertIsNotNone(cmd, phrase)
            self.assertEqual(cmd.action, "system_control")

    def test_risky_actions_require_confirmation_and_never_auto_execute(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ActionContext(Config(root=Path(tmp)))
            for phrase, expected_kind in (
                ("shutdown pc", "shutdown"),
                ("restart pc", "restart"),
                ("sign out", "sign_out"),
                ("put pc to sleep", "sleep_pc"),
                ("empty recycle bin", "empty_recycle_bin"),
                ("kill notepad", "kill_process"),
            ):
                with (
                    mock.patch("joe.actions.system_control.subprocess.Popen") as popen_mock,
                    mock.patch("joe.actions.system_control._run_ps") as ps_mock,
                ):
                    res = run(phrase, ctx)
                self.assertTrue(res.ok)
                self.assertIsInstance(res.plan, RiskyActionPlan)
                self.assertEqual(res.plan.kind, expected_kind)
                popen_mock.assert_not_called()
                ps_mock.assert_not_called()

            with mock.patch("joe.actions.system_control._run_ps", return_value=(0, "")) as ps_mock:
                exec_res = execute_risky_action(RiskyActionPlan("empty_recycle_bin", "", "Empty Recycle Bin"))
            self.assertTrue(exec_res.ok)
            ps_mock.assert_called_once()

    def test_timer_and_safe_controls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ActionContext(Config(root=Path(tmp)))
            t_res = run("set timer 2 minutes", ctx)
            self.assertTrue(t_res.ok)
            self.assertIsInstance(t_res.plan, TimerPlan)
            self.assertEqual(t_res.plan.seconds, 120)

            with mock.patch("joe.actions.system_control._tap_vk") as tap_mock:
                v_res = run("volume up", ctx)
            self.assertTrue(v_res.ok)
            tap_mock.assert_called_once()

            with mock.patch("joe.actions.system_control._run_ps", return_value=(0, "")) as ps_mock:
                b_res = run("set brightness 60", ctx)
            self.assertTrue(b_res.ok)
            ps_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
