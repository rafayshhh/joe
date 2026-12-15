"""Actions for searching past conversations and undoing recent reversible actions."""

from __future__ import annotations

from joe.actions.base import ActionContext, ActionResult
from joe.core.history_db import HistoryDB, humanize_ago
from joe.core.timeline import ActionTimeline


def run_search_history(argument: str, ctx: ActionContext) -> ActionResult:
    query = (argument or "").strip()
    if not query:
        return ActionResult.failure("What would you like me to search for in past conversations?")
    db = HistoryDB(ctx.config.root / "logs" / "joe.db")
    records = db.fts_search(query, limit=6)
    if not records:
        return ActionResult.failure(f'I couldn\'t find any past conversations about "{query}".')
    lines: list[str] = []
    for rec in records[:5]:
        ago = humanize_ago(rec.timestamp)
        speaker = "You" if rec.role == "user" else "Joe"
        snippet = rec.text.replace("\n", " ")[:120]
        lines.append(f"[{ago or rec.timestamp}] {speaker}: {snippet}")
    return ActionResult.success("\n".join(lines))


def run_undo_action(_argument: str, ctx: ActionContext) -> ActionResult:
    timeline = ActionTimeline(
        ctx.config.root / "logs" / "action_timeline.json",
        ctx.config.organize_history_path,
    )
    return timeline.undo_last()
