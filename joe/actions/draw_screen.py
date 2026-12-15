"""Screen ink action: builds a DrawPlan rendered by InkOverlay on the UI thread."""

from __future__ import annotations

import json
from dataclasses import dataclass

from joe.actions.base import ActionContext, ActionResult


@dataclass(frozen=True)
class DrawPlan:
    """Pending holographic ink shapes to render on InkOverlay."""

    shapes: list[dict]
    duration_ms: int = 8000


def parse_shapes(argument: str) -> list[dict]:
    raw = (argument or "").strip()
    if not raw or raw.lower() in {"clear", "erase", "off"}:
        return []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return [data]
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
        except json.JSONDecodeError:
            pass

    lowered = raw.lower()
    if lowered.startswith("circle"):
        return [{"type": "circle", "x": 0.5, "y": 0.5, "r": 70, "color": "magenta"}]
    if lowered.startswith("arrow"):
        return [{"type": "arrow", "x1": 0.45, "y1": 0.55, "x2": 0.65, "y2": 0.35, "color": "cyan"}]
    if lowered.startswith("box"):
        return [{"type": "box", "x": 0.35, "y": 0.35, "w": 0.3, "h": 0.2, "color": "cyan"}]
    return [{"type": "text", "x": 0.42, "y": 0.45, "text": raw[:80], "color": "cyan"}]


def run(argument: str, _ctx: ActionContext) -> ActionResult:
    raw = (argument or "").strip()
    if raw.lower() in {"clear", "erase", "off"}:
        return ActionResult.success("Cleared screen ink.", plan=DrawPlan(shapes=[]))
    shapes = parse_shapes(raw)
    return ActionResult.success("Drawing on screen.", plan=DrawPlan(shapes=shapes))
