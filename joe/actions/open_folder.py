"""Open any local folder/directory in Windows Explorer upon user request."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from rapidfuzz import fuzz

from joe.actions.base import ActionContext, ActionResult
from joe.core.config import expand

log = logging.getLogger(__name__)

_ALIASES: dict[str, str] = {
    "downloads": "%USERPROFILE%\\Downloads",
    "download": "%USERPROFILE%\\Downloads",
    "desktop": "%USERPROFILE%\\Desktop",
    "documents": "%USERPROFILE%\\Documents",
    "docs": "%USERPROFILE%\\Documents",
    "pictures": "%USERPROFILE%\\Pictures",
    "photos": "%USERPROFILE%\\Pictures",
    "screenshots": "%USERPROFILE%\\Pictures\\Screenshots",
    "videos": "%USERPROFILE%\\Videos",
    "music": "%USERPROFILE%\\Music",
    "home": "%USERPROFILE%",
    "userprofile": "%USERPROFILE%",
    "temp": "%TEMP%",
}

_SKIP_DIRS = {"node_modules", "__pycache__", ".git", ".venv", "venv", "AppData"}


def resolve_folder(query: str, ctx: ActionContext) -> Path | None:
    """Resolve a folder alias, explicit path, or shallow-searched directory name."""
    cleaned = (query or "").strip().strip('"').strip("'")
    if not cleaned:
        return None

    lowered = cleaned.lower()
    for prefix in ("my ", "the ", "folder ", "directory "):
        if lowered.startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
            lowered = cleaned.lower()
    if lowered.endswith(" folder"):
        cleaned = cleaned[:-7].strip()
        lowered = cleaned.lower()

    if lowered in {"joe", "project", "workspace"}:
        return ctx.config.root

    if lowered in _ALIASES:
        path = Path(expand(_ALIASES[lowered]))
        return path if path.is_dir() else None

    explicit = Path(expand(cleaned))
    if explicit.is_dir():
        return explicit

    search_roots = ctx.config.resolved_search_dirs()
    min_score = 80
    if "/" in cleaned or "\\" in cleaned:
        sep = "/" if "/" in cleaned else "\\"
        parent_q, child_q = cleaned.rsplit(sep, 1)
        parent_dir = resolve_folder(parent_q.strip(), ctx)
        if parent_dir is not None and child_q.strip():
            search_roots = [parent_dir]
            lowered = child_q.strip().lower()
            min_score = 72
    elif " on " in lowered or " in " in lowered:
        split_tok = " on " if " on " in lowered else " in "
        child_q, parent_q = lowered.split(split_tok, 1)
        parent_dir = resolve_folder(parent_q.strip(), ctx)
        if parent_dir is not None and child_q.strip():
            search_roots = [parent_dir]
            lowered = child_q.strip()
            min_score = 72

    best_score = 0.0
    best_path: Path | None = None
    for root in search_roots:
        if root.name.lower() == lowered:
            return root
        root_depth = len(root.parts)
        for dirpath, dirnames, _ in os.walk(root, onerror=lambda _e: None):
            current = Path(dirpath)
            if len(current.parts) - root_depth >= 3:
                dirnames.clear()
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
            for dname in dirnames:
                d_low = dname.lower()
                if d_low == lowered:
                    return current / dname
                score = fuzz.WRatio(lowered, d_low)
                if score > best_score and score >= min_score:
                    best_score = score
                    best_path = current / dname
    return best_path


def run(argument: str, ctx: ActionContext) -> ActionResult:
    folder = resolve_folder(argument, ctx)
    if folder is None:
        return ActionResult.failure(f'Could not find folder "{argument}".')

    log.info("Opening folder: %s", folder)
    try:
        if hasattr(os, "startfile"):
            os.startfile(str(folder))
        else:
            subprocess.Popen(["explorer.exe", str(folder)])
    except OSError as exc:
        log.warning("Could not open folder %s: %s", folder, exc)
        return ActionResult.failure(f"Could not open {folder.name}: {exc}")
    return ActionResult.success(f"Opened {folder.name}")
