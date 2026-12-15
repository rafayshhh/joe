"""Read and preview a local text/code/document file on request."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from joe.actions import find_files
from joe.actions.base import ActionContext, ActionResult
from joe.actions.open_folder import resolve_folder
from joe.core.config import expand

log = logging.getLogger(__name__)

_MAX_CHARS = 1400
_IN_FOLDER_RE = re.compile(r"^(.+?)\s+(?:in|on|at|from)\s+(?:the\s+|my\s+)?(.+)$", re.IGNORECASE)


def resolve_target_file(query: str, ctx: ActionContext) -> Path | None:
    raw = (query or "").strip().strip('"').strip("'")
    if not raw:
        return None
    direct = Path(expand(raw))
    if direct.is_file():
        return direct

    # Handle "<folder>/<file>" or "<file> in <folder>" without letting folder name poison fuzzy match.
    folder_part = ""
    file_part = raw
    if "/" in raw or "\\" in raw:
        sep = "/" if "/" in raw else "\\"
        head, tail = raw.rsplit(sep, 1)
        if head.strip() and tail.strip():
            folder_part = head.strip()
            file_part = tail.strip()
    else:
        m = _IN_FOLDER_RE.match(raw)
        if m:
            file_part = m.group(1).strip()
            folder_part = m.group(2).strip()

    if folder_part:
        folder_dir = resolve_folder(folder_part, ctx)
        if folder_dir is not None and folder_dir.is_dir():
            scoped = find_files.search_in_roots(file_part, [folder_dir], ctx)
            for match in scoped:
                if match.is_file():
                    return match
            return None
        file_part = raw

    res = find_files.run(file_part, ctx)
    for m in res.files:
        if m.is_file():
            return m
    return None


def run(argument: str, ctx: ActionContext) -> ActionResult:
    path = resolve_target_file(argument, ctx)
    if path is None:
        return ActionResult.failure(f'Could not find file "{argument}" to read.')

    try:
        with path.open("rb") as handle:
            head = handle.read(262_144)
        if b"\x00" in head[:4096]:
            return ActionResult.failure(f"{path.name} appears to be a binary file.")
        raw = head.decode("utf-8", errors="replace")
    except OSError as exc:
        log.warning("Could not read %s: %s", path, exc)
        return ActionResult.failure(f"Could not read {path.name}: {exc}")

    snippet = raw[:_MAX_CHARS].strip()
    if len(raw) > _MAX_CHARS:
        snippet += "\n... (truncated)"
    if not snippet:
        return ActionResult.success(f"{path.name} is empty.")
    return ActionResult.success(f"{path.name}:\n{snippet}")
