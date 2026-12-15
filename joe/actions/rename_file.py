"""Rename a file safely upon explicit user request."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from joe.actions.base import ActionContext, ActionResult
from joe.actions.read_file import resolve_target_file

log = logging.getLogger(__name__)

_SPLIT_RE = re.compile(r"\s+(?:to|into|as)\s+|->", re.IGNORECASE)


_RESERVED_WIN_NAMES: frozenset[str] = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def run(argument: str, ctx: ActionContext) -> ActionResult:
    parts = [p.strip().strip('"').strip("'") for p in _SPLIT_RE.split((argument or "").strip(), maxsplit=1)]
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return ActionResult.failure('Say what to rename and the new name, like "rename notes.txt to todo.txt".')

    src = resolve_target_file(parts[0], ctx)
    if src is None:
        return ActionResult.failure(f'Could not find "{parts[0]}" to rename.')

    raw_new = parts[1].strip()
    if raw_new in {"", ".", ".."} or "/" in raw_new or "\\" in raw_new:
        return ActionResult.failure("Please provide a valid file name.")

    new_name = Path(raw_new).name
    if not new_name or new_name in {".", ".."}:
        return ActionResult.failure("Please provide a valid file name.")

    # Sanitize Windows-illegal characters: < > : " | ? *
    new_name = re.sub(r'[<>:"|?*]', "_", new_name)
    if Path(new_name).stem.upper() in _RESERVED_WIN_NAMES:
        return ActionResult.failure(f'"{new_name}" is a reserved Windows device name.')
    if not Path(new_name).suffix and src.suffix:
        new_name = f"{new_name}{src.suffix}"
    dst = src.with_name(new_name)

    if dst.exists() and dst.resolve() != src.resolve():
        return ActionResult.failure(f'Cannot rename: "{dst.name}" already exists in {src.parent}.')

    try:
        src.rename(dst)
    except OSError as exc:
        log.warning("Rename failed %s -> %s: %s", src, dst, exc)
        return ActionResult.failure(f"Could not rename {src.name}: {exc}")

    log.info("Renamed %s -> %s", src, dst)
    return ActionResult.success(
        f"Renamed {src.name} to {dst.name}.",
        plan={"undo_kind": "rename_file", "src": str(src), "dst": str(dst)},
    )
