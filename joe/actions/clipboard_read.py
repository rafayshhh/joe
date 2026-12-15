"""Clipboard reading action (executed safely on the Qt UI thread)."""

from __future__ import annotations

from dataclasses import dataclass

from joe.actions.base import ActionContext, ActionResult


@dataclass(frozen=True)
class ClipboardPlan:
    """Requests reading QApplication.clipboard().text() on the UI thread."""

    instruction: str


def run(argument: str, _ctx: ActionContext) -> ActionResult:
    instruction = (argument or "").strip() or "Explain or summarize what I just copied."
    return ActionResult.success("Reading your clipboard...", plan=ClipboardPlan(instruction=instruction))
