"""Screen capture action: builds a ScreenshotPlan executed safely on the Qt UI thread."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from joe.actions.base import ActionContext, ActionResult
from joe.core.config import expand


@dataclass(frozen=True)
class ScreenshotPlan:
    """Pending screenshot capture to execute on the Qt UI thread."""

    destination: Path


_RESERVED_NAMES: frozenset[str] = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def _sanitize_name(raw: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]', "_", (raw or "").strip())
    cleaned = cleaned.strip(". ")
    if not cleaned:
        return ""
    if cleaned.lower().endswith(".png"):
        cleaned = cleaned[:-4]
    if cleaned.upper() in _RESERVED_NAMES:
        return ""
    return cleaned[:64]


def run(argument: str, _ctx: ActionContext) -> ActionResult:
    screenshots_dir = Path(expand(r"%USERPROFILE%\Pictures\Screenshots"))
    custom = _sanitize_name(argument)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filename = f"{custom}.png" if custom else f"joe_{stamp}.png"
    dest = screenshots_dir / filename
    if dest.exists():
        stem = dest.stem
        idx = 2
        while (screenshots_dir / f"{stem}_{idx}.png").exists():
            idx += 1
        filename = f"{stem}_{idx}.png"
        dest = screenshots_dir / filename
    return ActionResult.success(
        f"Saving screenshot to {filename}",
        plan=ScreenshotPlan(destination=dest),
    )
