"""Persistent SQLite archive of all Joe conversations and executed tasks."""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConversationRecord:
    id: int
    timestamp: str
    role: str
    text: str
    emotion: str
    source: str


@dataclass(frozen=True)
class TaskRecord:
    id: int
    timestamp: str
    action: str
    target: str
    ok: bool
    summary: str
    duration_ms: int


@dataclass(frozen=True)
class SummaryRecord:
    id: int
    created_at: str
    summary: str
    turn_count: int


def humanize_ago(timestamp_str: str, now: datetime | None = None) -> str:
    """Convert '%Y-%m-%d %H:%M:%S' into a natural relative phrase."""
    if not timestamp_str:
        return ""
    try:
        then = datetime.strptime(timestamp_str.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return timestamp_str
    current = now or datetime.now()
    delta = current - then
    seconds = max(0, int(delta.total_seconds()))
    if seconds < 120:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} minutes ago"
    if seconds < 7200:
        return "an hour ago"
    if delta.days == 0:
        return f"{seconds // 3600} hours ago"
    if delta.days == 1:
        return "yesterday"
    if delta.days < 7:
        return f"{delta.days} days ago"
    weeks = delta.days // 7
    return "last week" if weeks == 1 else f"{weeks} weeks ago"


_DB_LOCKS_GUARD = threading.Lock()
_DB_LOCKS: dict[Path, threading.RLock] = {}


def get_db_lock(path: Path) -> threading.RLock:
    """Return a process-wide RLock shared by all SQLite wrappers targeting the same file."""
    resolved = path.resolve()
    with _DB_LOCKS_GUARD:
        lock = _DB_LOCKS.get(resolved)
        if lock is None:
            lock = threading.RLock()
            _DB_LOCKS[resolved] = lock
        return lock


class HistoryDB:
    """Thread-safe SQLite archive for full conversation history & task telemetry."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = get_db_lock(path)
        self._fts_enabled = False
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self._path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    emotion TEXT NOT NULL DEFAULT 'warm',
                    source TEXT NOT NULL DEFAULT 'gemini'
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL DEFAULT '',
                    ok INTEGER NOT NULL DEFAULT 1,
                    summary TEXT NOT NULL DEFAULT '',
                    duration_ms INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS session_summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    turn_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_conv_ts ON conversations(id DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_ts ON tasks(id DESC)"
            )
            migrated = self._maybe_migrate_legacy(conn)
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS conversations_fts
                    USING fts5(text, role, emotion, content='conversations', content_rowid='id')
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS conv_ai AFTER INSERT ON conversations BEGIN
                        INSERT INTO conversations_fts(rowid, text, role, emotion)
                        VALUES (new.id, new.text, new.role, new.emotion);
                    END
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS conv_ad AFTER DELETE ON conversations BEGIN
                        INSERT INTO conversations_fts(conversations_fts, rowid, text, role, emotion)
                        VALUES('delete', old.id, old.text, old.role, old.emotion);
                    END
                    """
                )
                if migrated:
                    conn.execute("INSERT INTO conversations_fts(conversations_fts) VALUES('rebuild')")
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False
            conn.commit()

    def _maybe_migrate_legacy(self, conn: sqlite3.Connection) -> bool:
        """One-time migration from legacy logs/ana_history.db into logs/joe.db."""
        if self._path.name != "joe.db":
            return False
        legacy = self._path.with_name("ana_history.db")
        if not legacy.is_file():
            return False
        conv_count = int(conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0])
        task_count = int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
        if conv_count > 0 or task_count > 0:
            return False
        try:
            conn.execute("SAVEPOINT legacy_migration")
            old = sqlite3.connect(str(legacy), timeout=3.0)
            old.row_factory = sqlite3.Row
            try:
                for r in old.execute("SELECT timestamp, role, text, emotion, source FROM conversations ORDER BY id ASC"):
                    conn.execute(
                        "INSERT INTO conversations (timestamp, role, text, emotion, source) VALUES (?, ?, ?, ?, ?)",
                        (r["timestamp"], r["role"], r["text"], r["emotion"], r["source"]),
                    )
                for r in old.execute("SELECT timestamp, action, target, ok, summary, duration_ms FROM tasks ORDER BY id ASC"):
                    conn.execute(
                        "INSERT INTO tasks (timestamp, action, target, ok, summary, duration_ms) VALUES (?, ?, ?, ?, ?, ?)",
                        (r["timestamp"], r["action"], r["target"], r["ok"], r["summary"], r["duration_ms"]),
                    )
                for r in old.execute("SELECT created_at, summary, turn_count FROM session_summaries ORDER BY id ASC"):
                    conn.execute(
                        "INSERT INTO session_summaries (created_at, summary, turn_count) VALUES (?, ?, ?)",
                        (r["created_at"], r["summary"], r["turn_count"]),
                    )
            finally:
                old.close()
            conn.execute("RELEASE SAVEPOINT legacy_migration")
            log.info("Migrated legacy history from %s into %s", legacy, self._path)
            return True
        except sqlite3.Error as exc:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT legacy_migration")
                conn.execute("RELEASE SAVEPOINT legacy_migration")
            except sqlite3.Error:
                pass
            log.warning("Could not migrate legacy history %s: %s", legacy, exc)
            return False

    def log_turn(
        self,
        role: str,
        text: str,
        emotion: str = "warm",
        source: str = "gemini",
        timestamp: str | None = None,
    ) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        ts = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO conversations (timestamp, role, text, emotion, source) VALUES (?, ?, ?, ?, ?)",
                (ts, role, clean, emotion or "warm", source or "gemini"),
            )
            conn.commit()

    def log_task(
        self,
        action: str,
        target: str = "",
        *,
        ok: bool = True,
        summary: str = "",
        duration_ms: int = 0,
        timestamp: str | None = None,
    ) -> None:
        if not action or action in {"chat", "unknown"}:
            return
        ts = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO tasks (timestamp, action, target, ok, summary, duration_ms) VALUES (?, ?, ?, ?, ?, ?)",
                (ts, action, target or "", 1 if ok else 0, (summary or "")[:300], max(0, int(duration_ms))),
            )
            conn.commit()

    def search_conversations(self, query: str = "", limit: int = 200) -> list[ConversationRecord]:
        q = (query or "").strip()
        with self._lock, self._connect() as conn:
            if q:
                like = f"%{q}%"
                rows = conn.execute(
                    "SELECT id, timestamp, role, text, emotion, source FROM conversations "
                    "WHERE text LIKE ? OR role LIKE ? OR emotion LIKE ? "
                    "ORDER BY id DESC LIMIT ?",
                    (like, like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, timestamp, role, text, emotion, source FROM conversations "
                    "ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            ConversationRecord(
                id=int(r["id"]),
                timestamp=str(r["timestamp"]),
                role=str(r["role"]),
                text=str(r["text"]),
                emotion=str(r["emotion"]),
                source=str(r["source"]),
            )
            for r in rows
        ]

    def search_tasks(self, query: str = "", limit: int = 200) -> list[TaskRecord]:
        q = (query or "").strip()
        with self._lock, self._connect() as conn:
            if q:
                like = f"%{q}%"
                rows = conn.execute(
                    "SELECT id, timestamp, action, target, ok, summary, duration_ms FROM tasks "
                    "WHERE action LIKE ? OR target LIKE ? OR summary LIKE ? "
                    "ORDER BY id DESC LIMIT ?",
                    (like, like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, timestamp, action, target, ok, summary, duration_ms FROM tasks "
                    "ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            TaskRecord(
                id=int(r["id"]),
                timestamp=str(r["timestamp"]),
                action=str(r["action"]),
                target=str(r["target"]),
                ok=bool(r["ok"]),
                summary=str(r["summary"]),
                duration_ms=int(r["duration_ms"]),
            )
            for r in rows
        ]

    def stats(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            conv_count = int(conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0])
            task_count = int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
            ok_count = int(conn.execute("SELECT COUNT(*) FROM tasks WHERE ok = 1").fetchone()[0])
        return {
            "conversations": conv_count,
            "tasks": task_count,
            "tasks_ok": ok_count,
        }

    def fts_search(self, query: str, limit: int = 10) -> list[ConversationRecord]:
        """Full-text BM25 search across all archived conversations."""
        q = (query or "").strip()
        if not q:
            return self.search_conversations("", limit=limit)
        if not self._fts_enabled:
            return self.search_conversations(q, limit=limit)
        tokens = [t.strip('"*') for t in q.split() if t.strip('"*')]
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{t}"' for t in tokens[:8])
        with self._lock, self._connect() as conn:
            try:
                rows = conn.execute(
                    "SELECT c.id, c.timestamp, c.role, c.text, c.emotion, c.source "
                    "FROM conversations_fts f "
                    "JOIN conversations c ON c.id = f.rowid "
                    "WHERE conversations_fts MATCH ? "
                    "ORDER BY bm25(conversations_fts) LIMIT ?",
                    (fts_query, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                return self.search_conversations(q, limit=limit)
        return [
            ConversationRecord(
                id=int(r["id"]),
                timestamp=str(r["timestamp"]),
                role=str(r["role"]),
                text=str(r["text"]),
                emotion=str(r["emotion"]),
                source=str(r["source"]),
            )
            for r in rows
        ]

    def save_summary(self, summary: str, turn_count: int = 0) -> None:
        clean = " ".join((summary or "").split()).strip()
        if not clean:
            return
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO session_summaries (created_at, summary, turn_count) VALUES (?, ?, ?)",
                (ts, clean[:600], max(0, int(turn_count))),
            )
            conn.commit()

    def recent_summaries(self, limit: int = 3) -> list[SummaryRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, summary, turn_count FROM session_summaries ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            SummaryRecord(
                id=int(r["id"]),
                created_at=str(r["created_at"]),
                summary=str(r["summary"]),
                turn_count=int(r["turn_count"]),
            )
            for r in rows
        ]

    def last_turn_timestamp(self) -> str:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT timestamp FROM conversations ORDER BY id DESC LIMIT 1").fetchone()
        return str(row["timestamp"]) if row else ""

    def recent_chronological(self, limit: int = 40) -> list[ConversationRecord]:
        """Return the latest `limit` conversation turns in chronological order."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, timestamp, role, text, emotion, source "
                "FROM conversations ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        records = [
            ConversationRecord(
                id=int(r["id"]),
                timestamp=str(r["timestamp"]),
                role=str(r["role"]),
                text=str(r["text"]),
                emotion=str(r["emotion"]),
                source=str(r["source"]),
            )
            for r in rows
        ]
        records.reverse()
        return records

    def conversations_by_date(self, query: str = "", limit: int = 300) -> dict[str, list[ConversationRecord]]:
        """Group conversations by YYYY-MM-DD (using FTS5 when query is provided)."""
        q = (query or "").strip()
        records = self.fts_search(q, limit=limit) if q else self.search_conversations("", limit=limit)
        grouped: dict[str, list[ConversationRecord]] = {}
        for rec in records:
            day = rec.timestamp[:10] if len(rec.timestamp) >= 10 else "Unknown"
            grouped.setdefault(day, []).append(rec)
        return grouped

    def delete_conversation(self, record_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM conversations WHERE id = ?", (int(record_id),))
            conn.commit()
            return cur.rowcount > 0

    def delete_conversations_for_date(self, date_str: str) -> int:
        prefix = (date_str or "").strip()
        if not prefix:
            return 0
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM conversations WHERE timestamp LIKE ?", (f"{prefix}%",))
            conn.commit()
            return int(cur.rowcount)

    def export_markdown(self, query: str = "", limit: int = 500) -> str:
        """Render archived conversations grouped by date as Markdown."""
        grouped = self.conversations_by_date(query, limit=limit)
        if not grouped:
            return "# Joe Chat History\n\n_No conversations recorded._\n"
        lines = ["# Joe Chat History", ""]
        for day in sorted(grouped.keys(), reverse=True):
            lines.append(f"## {day}")
            lines.append("")
            for rec in sorted(grouped[day], key=lambda r: (r.timestamp, r.id)):
                speaker = "You" if rec.role == "user" else "Joe"
                time_part = rec.timestamp[11:19] if len(rec.timestamp) >= 19 else rec.timestamp
                lines.append(f"- **{time_part} — {speaker}** _({rec.emotion})_: {rec.text}")
            lines.append("")
        return "\n".join(lines)

    def clear(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM conversations")
            conn.execute("DELETE FROM tasks")
            conn.execute("DELETE FROM session_summaries")
            conn.commit()
