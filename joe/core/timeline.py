"""Unified reversible action timeline for Joe."""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

from joe.actions.base import ActionResult
from joe.actions.organize_files import undo_last as undo_organize

log = logging.getLogger(__name__)

_MAX_ENTRIES = 200


class ActionTimeline:
    """Logs reversible actions to disk and supports undoing the most recent deed."""

    def __init__(self, path: Path, organize_history_path: Path | None = None) -> None:
        self._path = path
        self._organize_history_path = organize_history_path or (path.parent / "organize_history.json")
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        try:
            if not self._path.is_file():
                return []
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _save(self, entries: list[dict]) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._path.with_suffix(".tmp")
            tmp_path.write_text(
                json.dumps(entries[-_MAX_ENTRIES:], indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp_path, self._path)
        except OSError:
            log.warning("Could not save action timeline to %s", self._path)

    def record(
        self,
        action: str,
        target: str,
        *,
        undo_kind: str = "",
        undo_data: dict | None = None,
    ) -> None:
        if not action:
            return
        with self._lock:
            entries = self._load()
            entries.append(
                {
                    "timestamp": datetime.now().isoformat(timespec="seconds"),
                    "action": action,
                    "target": target,
                    "undo_kind": undo_kind,
                    "undo_data": undo_data or {},
                }
            )
            self._save(entries)

    def recent(self, limit: int = 20) -> list[dict]:
        if limit <= 0:
            return []
        with self._lock:
            return list(reversed(self._load()[-limit:]))

    def undo_last(self) -> ActionResult:
        with self._lock:
            entries = self._load()
            while entries:
                entry = entries.pop()
                kind = entry.get("undo_kind", "")
                data = entry.get("undo_data") or {}
                if kind == "rename_file":
                    src = Path(str(data.get("src", "")))
                    dst = Path(str(data.get("dst", "")))
                    if dst.exists() and not src.exists():
                        try:
                            dst.rename(src)
                            self._save(entries)
                            return ActionResult.success(f"Renamed {dst.name} back to {src.name}.")
                        except OSError as exc:
                            return ActionResult.failure(f"Could not undo rename: {exc}")
                elif kind == "organize_files":
                    res = undo_organize(self._organize_history_path)
                    if res.ok:
                        self._save(entries)
                    return res
            return ActionResult.failure("There is no recent reversible action to undo.")
