"""SQLite-backed API token & audio usage tracker for Joe (logs/joe.db)."""

from __future__ import annotations

import csv
import io
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from joe.core.keys import mask_key

log = logging.getLogger(__name__)

# Approximate per-1M-token USD pricing (input, output) for cost estimation
_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-flash-lite": (0.075, 0.30),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-3-flash": (0.15, 0.60),
    "gemini-3.1-flash-lite": (0.075, 0.30),
    "gemini-2.5-pro": (1.25, 10.0),
    "tts": (0.15, 0.60),
}
DEFAULT_DAILY_KEY_RPD_LIMIT = 1500


def estimate_cost_usd(model: str, prompt_tokens: int, output_tokens: int) -> float:
    low = (model or "").lower()
    in_rate, out_rate = (0.10, 0.40)
    for prefix, rates in _PRICING_PER_1M.items():
        if prefix in low:
            in_rate, out_rate = rates
            break
    return round((prompt_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0, 6)


def extract_usage_metadata(response: object) -> tuple[int, int, int, int]:
    """Return (prompt_tokens, output_tokens, thinking_tokens, total_tokens) from a Gemini response."""
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return 0, 0, 0, 0
    prompt = int(getattr(meta, "prompt_token_count", 0) or 0)
    output = int(getattr(meta, "candidates_token_count", 0) or 0)
    thinking = int(getattr(meta, "thoughts_token_count", 0) or 0)
    total = int(getattr(meta, "total_token_count", 0) or (prompt + output + thinking))
    return prompt, output, thinking, total


def format_key_label(key_num: int, api_key: str) -> str:
    return f"key #{key_num} ({mask_key(api_key)})" if api_key else f"key #{key_num}"


from joe.core.history_db import get_db_lock


class UsageTracker:
    """Thread-safe SQLite tracker for Gemini token usage and Groq Whisper audio."""

    def __init__(self, db_path: Path, daily_key_limit: int = DEFAULT_DAILY_KEY_RPD_LIMIT) -> None:
        self._path = db_path
        self._daily_limit = max(1, int(daily_key_limit))
        self._lock = get_db_lock(db_path)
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
                CREATE TABLE IF NOT EXISTS api_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    feature TEXT NOT NULL,
                    action TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    key_label TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'ok',
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    thinking_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    audio_seconds REAL NOT NULL DEFAULT 0.0,
                    request_count INTEGER NOT NULL DEFAULT 1,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0.0
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_ts ON api_usage(timestamp DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_feat ON api_usage(feature)")

    def record_gemini(
        self,
        *,
        feature: str,
        action: str = "",
        model: str = "",
        key_label: str = "",
        status: str = "ok",
        latency_ms: int = 0,
        response: object | None = None,
        prompt_tokens: int = 0,
        output_tokens: int = 0,
        thinking_tokens: int = 0,
        total_tokens: int = 0,
    ) -> None:
        if response is not None:
            p, o, th, tot = extract_usage_metadata(response)
            prompt_tokens = prompt_tokens or p
            output_tokens = output_tokens or o
            thinking_tokens = thinking_tokens or th
            total_tokens = total_tokens or tot
        cost = estimate_cost_usd(model, prompt_tokens, output_tokens + thinking_tokens)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO api_usage (
                    timestamp, feature, action, model, key_label, status,
                    latency_ms, prompt_tokens, output_tokens, thinking_tokens,
                    total_tokens, audio_seconds, request_count, estimated_cost_usd
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 1, ?)
                """,
                (
                    ts,
                    feature,
                    action or "",
                    model or "",
                    key_label or "",
                    status or "ok",
                    max(0, int(latency_ms)),
                    max(0, int(prompt_tokens)),
                    max(0, int(output_tokens)),
                    max(0, int(thinking_tokens)),
                    max(0, int(total_tokens)),
                    cost,
                ),
            )

    def record_groq_stt(
        self,
        *,
        model: str,
        audio_seconds: float,
        status: str = "ok",
        latency_ms: int = 0,
    ) -> None:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        # Groq Whisper Turbo ~$0.04/hr
        cost = round((max(0.0, audio_seconds) / 3600.0) * 0.04, 6)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO api_usage (
                    timestamp, feature, action, model, key_label, status,
                    latency_ms, prompt_tokens, output_tokens, thinking_tokens,
                    total_tokens, audio_seconds, request_count, estimated_cost_usd
                ) VALUES (?, 'stt', 'transcribe', ?, 'groq', ?, ?, 0, 0, 0, 0, ?, 1, ?)
                """,
                (ts, model or "whisper-large-v3-turbo", status, max(0, int(latency_ms)), round(max(0.0, audio_seconds), 2), cost),
            )

    def _cutoff(self, days: int) -> str:
        if days <= 0:
            return ""
        if days == 1:
            return datetime.now().strftime("%Y-%m-%d 00:00:00")
        dt = datetime.now() - timedelta(days=days - 1)
        return dt.strftime("%Y-%m-%d 00:00:00")

    def summary(self, days: int = 1) -> dict:
        cutoff = self._cutoff(days)
        where = "WHERE timestamp >= ?" if cutoff else ""
        params = (cutoff,) if cutoff else ()
        with self._lock, self._connect() as conn:
            totals_row = conn.execute(
                f"SELECT COALESCE(SUM(total_tokens),0) AS tot, COALESCE(SUM(prompt_tokens),0) AS inp, "
                f"COALESCE(SUM(output_tokens),0) AS outp, COALESCE(SUM(thinking_tokens),0) AS thk, "
                f"COALESCE(SUM(estimated_cost_usd),0) AS cost, COALESCE(SUM(request_count),0) AS reqs, "
                f"COALESCE(SUM(audio_seconds),0) AS audio_s FROM api_usage {where}",
                params,
            ).fetchone()

            by_feature = [
                dict(r)
                for r in conn.execute(
                    f"SELECT feature, SUM(total_tokens) AS tokens, SUM(request_count) AS reqs, "
                    f"SUM(audio_seconds) AS audio_s, SUM(estimated_cost_usd) AS cost "
                    f"FROM api_usage {where} GROUP BY feature ORDER BY tokens DESC, reqs DESC",
                    params,
                ).fetchall()
            ]
            by_model = [
                dict(r)
                for r in conn.execute(
                    f"SELECT model, SUM(total_tokens) AS tokens, SUM(request_count) AS reqs, "
                    f"SUM(estimated_cost_usd) AS cost FROM api_usage {where} "
                    f"GROUP BY model ORDER BY tokens DESC, reqs DESC",
                    params,
                ).fetchall()
            ]
            by_key = [
                dict(r)
                for r in conn.execute(
                    f"SELECT key_label, SUM(total_tokens) AS tokens, SUM(request_count) AS reqs, "
                    f"SUM(CASE WHEN status='429' THEN 1 ELSE 0 END) AS rate_limits "
                    f"FROM api_usage {where} GROUP BY key_label ORDER BY reqs DESC",
                    params,
                ).fetchall()
            ]
            forensics = [
                dict(r)
                for r in conn.execute(
                    f"SELECT action, SUM(total_tokens) AS tokens, SUM(request_count) AS reqs, "
                    f"SUM(estimated_cost_usd) AS cost FROM api_usage "
                    f"{where + ' AND ' if where else 'WHERE '}feature = 'forensics' "
                    f"GROUP BY action ORDER BY tokens DESC",
                    params,
                ).fetchall()
            ]
            top_expensive = [
                dict(r)
                for r in conn.execute(
                    f"SELECT timestamp, feature, action, model, key_label, total_tokens, estimated_cost_usd "
                    f"FROM api_usage {where} ORDER BY estimated_cost_usd DESC, total_tokens DESC LIMIT 10",
                    params,
                ).fetchall()
            ]

            today_cutoff = self._cutoff(1)
            today_keys = conn.execute(
                "SELECT key_label, SUM(request_count) AS reqs FROM api_usage "
                "WHERE timestamp >= ? AND key_label LIKE 'key #%' GROUP BY key_label",
                (today_cutoff,),
            ).fetchall()

        warnings: list[str] = []
        quotas: list[dict] = []
        for row in today_keys:
            k_lbl = str(row["key_label"])
            reqs = int(row["reqs"] or 0)
            rem = max(0, self._daily_limit - reqs)
            quotas.append({"key_label": k_lbl, "used": reqs, "limit": self._daily_limit, "remaining": rem})
            if reqs >= int(self._daily_limit * 0.8):
                warnings.append(f"WARNING: {k_lbl} at {reqs}/{self._daily_limit} daily requests ({rem} remaining).")

        return {
            "total_tokens": int(totals_row["tot"]),
            "prompt_tokens": int(totals_row["inp"]),
            "output_tokens": int(totals_row["outp"]),
            "thinking_tokens": int(totals_row["thk"]),
            "estimated_cost_usd": float(totals_row["cost"]),
            "requests": int(totals_row["reqs"]),
            "audio_seconds": float(totals_row["audio_s"]),
            "by_feature": by_feature,
            "by_model": by_model,
            "by_key": by_key,
            "forensics": forensics,
            "top_expensive": top_expensive,
            "quotas": quotas,
            "warnings": warnings,
        }

    def format_report(self, days: int = 1) -> str:
        s = self.summary(days=days)
        label = {1: "TODAY", 7: "LAST 7 DAYS", 30: "LAST 30 DAYS", 0: "ALL TIME"}.get(days, f"LAST {days} DAYS")
        lines = [
            f"=== TOKEN & AUDIO USAGE ({label}) ===",
            f"Total Tokens: {s['total_tokens']:,} (prompt {s['prompt_tokens']:,} | output {s['output_tokens']:,} | thinking {s['thinking_tokens']:,})",
            f"Total Requests: {s['requests']:,} | Groq Audio: {s['audio_seconds']:.1f}s | Est. Cost: ${s['estimated_cost_usd']:.4f}",
            "",
        ]
        if s["warnings"]:
            lines.extend(s["warnings"])
            lines.append("")

        def _bars(title: str, rows: list[dict], name_key: str) -> None:
            lines.append(f"--- {title} ---")
            if not rows:
                lines.append("  (no data)")
                return
            max_v = max(max(int(r.get("tokens") or 0), int(r.get("reqs") or 0)) for r in rows) or 1
            for r in rows:
                val = int(r.get("tokens") or 0)
                reqs = int(r.get("reqs") or 0)
                bar_len = max(1, round((val if val else reqs) / max_v * 18))
                bar = "#" * bar_len
                lines.append(f"  {str(r.get(name_key) or '-')[:24]:24} | {bar:18} | {val:,} tok ({reqs} reqs)")
            lines.append("")

        _bars("BY FEATURE", s["by_feature"], "feature")
        _bars("BY MODEL", s["by_model"], "model")
        _bars("BY API KEY", s["by_key"], "key_label")

        lines.append("--- FORENSICS TOKEN BREAKDOWN ---")
        if s["forensics"]:
            for r in s["forensics"]:
                lines.append(f"  {r['action'] or 'inspect'}: {int(r['tokens']):,} tokens ({int(r['reqs'])} reqs, ${float(r['cost']):.4f})")
        else:
            lines.append("  No forensic LLM tokens used in this window.")
        lines.append("")

        if s["quotas"]:
            lines.append("--- ESTIMATED DAILY KEY QUOTA ---")
            for q in s["quotas"]:
                lines.append(f"  {q['key_label']}: {q['used']}/{q['limit']} used (~{q['remaining']} remaining)")
            lines.append("")

        lines.append("--- TOP 10 MOST EXPENSIVE REQUESTS ---")
        if s["top_expensive"]:
            for r in s["top_expensive"]:
                lines.append(
                    f"  [{r['timestamp']}] {r['feature']}/{r['action']} ({r['model']}, {r['key_label']}) "
                    f"-> {int(r['total_tokens']):,} tok (${float(r['estimated_cost_usd']):.5f})"
                )
        else:
            lines.append("  (no requests recorded)")
        return "\n".join(lines)

    def export_csv(self, days: int = 0) -> str:
        cutoff = self._cutoff(days)
        where = "WHERE timestamp >= ?" if cutoff else ""
        params = (cutoff,) if cutoff else ()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "timestamp", "feature", "action", "model", "key_label", "status",
            "latency_ms", "prompt_tokens", "output_tokens", "thinking_tokens",
            "total_tokens", "audio_seconds", "request_count", "estimated_cost_usd",
        ])
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT timestamp, feature, action, model, key_label, status, latency_ms, "
                f"prompt_tokens, output_tokens, thinking_tokens, total_tokens, audio_seconds, "
                f"request_count, estimated_cost_usd FROM api_usage {where} ORDER BY id DESC",
                params,
            ).fetchall()
        for r in rows:
            writer.writerow(list(r))
        return buf.getvalue()
