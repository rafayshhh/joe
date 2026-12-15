"""Processes spoken/typed turns and executes actions off the UI thread."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from joe.actions import ActionContext, ActionResult, run_action
from joe.core.brain import BrainResponse, JoeBrain
from joe.core.config import Config
from joe.core.mcp_client import McpManager, TaintGuard
from joe.core.parser import UNKNOWN
from joe.core.timeline import ActionTimeline

log = logging.getLogger(__name__)

DID_NOT_GET_THAT = "I didn't quite catch that."


@dataclass
class TurnOutcome:
    """Result of one user turn: Joe's conversational response + optional action outcome."""

    response: BrainResponse
    action_result: ActionResult | None = None
    background: bool = False


class _CommandTask(QRunnable):
    def __init__(
        self,
        runner: CommandRunner,
        text: str,
        *,
        input_mode: str = "voice",
        skip_memory: bool = False,
        image_bytes: bytes | None = None,
        background: bool = False,
    ) -> None:
        super().__init__()
        self._runner = runner
        self._text = text
        self._input_mode = input_mode
        self._skip_memory = skip_memory
        self._image_bytes = image_bytes
        self._background = background

    def run(self) -> None:
        outcome = self._runner.execute_turn(
            self._text,
            input_mode=self._input_mode,
            skip_memory=self._skip_memory,
            image_bytes=self._image_bytes,
            background=self._background,
        )
        self._runner.task_finished.emit(outcome)


class CommandRunner(QObject):
    """Runs JoeBrain and any tool action on a worker pool, off the UI thread."""

    completed = pyqtSignal(object)  # TurnOutcome, emitted on the UI thread
    task_finished = pyqtSignal(object)  # internal, emitted on worker thread

    def __init__(self, config: Config, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.context = ActionContext(config=config)
        self.brain = JoeBrain(config)
        self.parser = self.brain
        self.timeline = ActionTimeline(
            config.root / "logs" / "action_timeline.json",
            config.organize_history_path,
        )
        self.taint_guard = TaintGuard()
        self.mcp = McpManager(config.root / "mcp_servers.json", guard=self.taint_guard)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self.task_finished.connect(self._on_task_finished)

    def _on_task_finished(self, outcome: TurnOutcome) -> None:
        self.completed.emit(outcome)

    def submit(
        self,
        text: str,
        *,
        input_mode: str = "voice",
        skip_memory: bool = False,
        image_bytes: bytes | None = None,
        background: bool = False,
    ) -> None:
        self._pool.start(
            _CommandTask(
                self,
                text,
                input_mode=input_mode,
                skip_memory=skip_memory,
                image_bytes=image_bytes,
                background=background,
            )
        )

    def execute(self, text: str) -> ActionResult:
        """Compatibility helper returning ActionResult directly."""
        outcome = self.execute_turn(text)
        if outcome.action_result is not None:
            return outcome.action_result
        ok = outcome.response.action != UNKNOWN
        return ActionResult(ok, outcome.response.reply or DID_NOT_GET_THAT)

    def execute_turn(
        self,
        text: str,
        *,
        input_mode: str = "voice",
        skip_memory: bool = False,
        image_bytes: bytes | None = None,
        background: bool = False,
    ) -> TurnOutcome:
        """Process one conversational or action turn. Never raises."""
        if self.context.config.stt.log_transcripts:
            log.info("pipeline raw: %r", text)
        else:
            log.info("pipeline raw hidden (%d words)", len((text or "").split()))

        try:
            response = self.brain.respond(
                text,
                input_mode=input_mode,
                skip_memory=skip_memory,
                image_bytes=image_bytes,
                allow_empty_reply=background,
            )
        except Exception as exc:
            log.error("pipeline brain error: %s", type(exc).__name__)
            fallback = BrainResponse(
                action=UNKNOWN,
                argument="",
                reply=DID_NOT_GET_THAT,
                emotion="attentive",
                keep_listening=False,
                raw=text,
                source="error",
            )
            return TurnOutcome(fallback, ActionResult.failure(DID_NOT_GET_THAT), background=background)

        no_arg_actions = {
            "organize_files",
            "undo_organize",
            "undo_action",
            "search_past_conversations",
            "take_screenshot",
            "look_at_screen",
            "lookout_watch",
            "read_clipboard",
            "media_control",
            "draw_screen",
            "open_vscode",
            "open_terminal",
            "system_status",
            "system_specs",
            "storage_health",
            "temperatures",
            "forensic_inspect",
            "paste_text",
            "open_folder",
        }
        extra = getattr(response, "extra_actions", ()) or ()
        # Check the entire plan before any effects, including UI-only actions.
        # Image/background trust belongs to this turn, never reset shared MCP
        # trust from a concurrent worker.
        local_guard = TaintGuard()
        if image_bytes is not None or background:
            local_guard.mark_tainted()
        for name, _ in ((response.action, response.argument), *extra):
            if self.taint_guard.requires_confirmation(name) or local_guard.requires_confirmation(name):
                message = "Action blocked after external input. Review it before issuing a separate command."
                blocked = BrainResponse(action=UNKNOWN, argument="", reply=message, source="policy")
                return TurnOutcome(blocked, ActionResult.failure(message), background=background)
            if name in {"read_clipboard", "read_file", "look_at_screen", "browser_automate", "search_web"}:
                local_guard.mark_tainted()
        if response.action in {"chat", "sleep", "open_dashboard", "start_dictation", "stop_dictation"} and not extra:
            return TurnOutcome(response, None, background=background)

        if response.action == UNKNOWN:
            return TurnOutcome(
                response,
                ActionResult.failure(response.reply or DID_NOT_GET_THAT),
                background=background,
            )

        if response.action not in {"chat", "sleep", "open_dashboard", "start_dictation", "stop_dictation"}:
            if response.action not in no_arg_actions and not response.argument:
                return TurnOutcome(
                    response,
                    ActionResult.failure(response.reply or DID_NOT_GET_THAT),
                    background=background,
                )

        import time

        results: list[ActionResult] = []
        actions_to_run: list[tuple[str, str]] = []
        if response.action not in {"chat", "sleep", "open_dashboard", "start_dictation", "stop_dictation"}:
            actions_to_run.append((response.action, response.argument))
        for ex_act, ex_arg in extra:
            if ex_act in no_arg_actions or ex_arg:
                actions_to_run.append((ex_act, ex_arg))

        for act_name, act_arg in actions_to_run:
            t0 = time.monotonic()
            log.info("Running %s from %s", act_name, response.source)
            res = run_action(act_name, act_arg, self.context)
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            self.brain.history_db.log_task(
                act_name,
                act_arg,
                ok=res.ok,
                summary=res.message,
                duration_ms=elapsed_ms,
            )
            if res.ok and isinstance(res.plan, dict) and res.plan.get("undo_kind"):
                self.timeline.record(
                    act_name,
                    act_arg,
                    undo_kind=str(res.plan["undo_kind"]),
                    undo_data=res.plan,
                )
            log.info("pipeline result: ok=%s", res.ok)
            results.append(res)

        if len(results) == 1:
            return TurnOutcome(response, results[0], background=background)

        combined_ok = all(r.ok for r in results)
        combined_msg = "\n".join(r.message for r in results if r.message)
        combined_files = [f for r in results for f in r.files]
        last_plan = next((r.plan for r in reversed(results) if r.plan is not None), None)
        return TurnOutcome(
            response,
            ActionResult(combined_ok, combined_msg, combined_files, last_plan),
            background=background,
        )

    def wait_for_done(self, timeout_ms: int = 15000) -> bool:
        return self._pool.waitForDone(timeout_ms)

    def shutdown(self, timeout_ms: int = 3000) -> None:
        self._pool.waitForDone(timeout_ms)
        self.mcp.shutdown()
