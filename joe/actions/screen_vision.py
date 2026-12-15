"""Multimodal screen vision & lookout actions (captured safely on the Qt UI thread)."""

from __future__ import annotations

from dataclasses import dataclass

from joe.actions.base import ActionContext, ActionResult


@dataclass(frozen=True)
class VisionPlan:
    """Requests a screen capture + multimodal Gemini analysis on the UI thread."""

    question: str


@dataclass(frozen=True)
class LookoutPlan:
    """Starts or stops a background Lookout screen-change watcher."""

    condition: str
    stop: bool = False


def run_look(argument: str, _ctx: ActionContext) -> ActionResult:
    question = (argument or "").strip() or "Describe what is on my screen and help if anything needs attention."
    return ActionResult.success("Looking at your screen...", plan=VisionPlan(question=question))


def run_lookout(argument: str, _ctx: ActionContext) -> ActionResult:
    raw = (argument or "").strip()
    if not raw or raw.lower() in {"stop", "off", "cancel"}:
        return ActionResult.success("Stopped watching the screen.", plan=LookoutPlan(condition="", stop=True))
    return ActionResult.success(f"Watching the screen for: {raw}", plan=LookoutPlan(condition=raw, stop=False))
