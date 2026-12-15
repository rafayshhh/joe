"""Lightweight stdio JSON-RPC 2.0 MCP client with cross-plugin taint guarding."""

from __future__ import annotations

import json
import logging
import queue
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# New and externally connected tools require review before they can run on
# untrusted input. Only local, non-mutating operations are eligible here.
SAFE_ACTIONS = frozenset({"chat", "find_files", "system_status", "system_specs", "temperatures"})


class TaintGuard:
    """Tracks whether untrusted external MCP data entered the current turn."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tainted = False

    @property
    def tainted(self) -> bool:
        with self._lock:
            return self._tainted

    def mark_tainted(self) -> None:
        with self._lock:
            self._tainted = True

    def reset(self) -> None:
        with self._lock:
            self._tainted = False

    def requires_confirmation(self, action: str) -> bool:
        with self._lock:
            return self._tainted and action not in SAFE_ACTIONS


@dataclass(frozen=True)
class McpServerSpec:
    name: str
    command: str
    args: tuple[str, ...] = ()


class McpManager:
    """Manages configured stdio MCP servers from mcp_servers.json."""

    def __init__(self, config_path: Path, rpc_timeout_s: float = 10.0, *, guard: TaintGuard | None = None) -> None:
        self.guard = guard or TaintGuard()
        self._config_path = config_path
        self._rpc_timeout_s = max(1.0, float(rpc_timeout_s))
        self._lock = threading.Lock()
        self._procs: dict[str, subprocess.Popen] = {}
        self._stdout_queues: dict[int, queue.Queue[str | None]] = {}
        self._req_id = 0
        self.specs: dict[str, McpServerSpec] = self._load_specs()

    def _load_specs(self) -> dict[str, McpServerSpec]:
        if not self._config_path.is_file():
            return {}
        try:
            data = json.loads(self._config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.warning("Could not parse %s", self._config_path)
            return {}
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            return {}
        out: dict[str, McpServerSpec] = {}
        for name, cfg in servers.items():
            if not isinstance(cfg, dict) or not cfg.get("command"):
                continue
            args = tuple(str(a) for a in (cfg.get("args") or []))
            out[str(name)] = McpServerSpec(name=str(name), command=str(cfg["command"]), args=args)
        return out

    def _ensure_server(self, name: str) -> subprocess.Popen | None:
        spec = self.specs.get(name)
        if spec is None:
            return None
        proc = self._procs.get(name)
        if proc is not None and proc.poll() is None:
            return proc
        proc = subprocess.Popen(
            [spec.command, *spec.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        out_q: queue.Queue[str | None] = queue.Queue()
        self._stdout_queues[proc.pid] = out_q

        def _read_stdout() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    out_q.put(line)
            except (OSError, ValueError):
                pass
            finally:
                out_q.put(None)

        def _drain_stderr() -> None:
            try:
                assert proc.stderr is not None
                for line in proc.stderr:
                    log.debug("MCP[%s] stderr: %s", name, line.rstrip())
            except (OSError, ValueError):
                pass

        threading.Thread(target=_read_stdout, name=f"mcp-out-{name}", daemon=True).start()
        threading.Thread(target=_drain_stderr, name=f"mcp-err-{name}", daemon=True).start()
        self._procs[name] = proc
        init_resp = self._rpc(
            proc,
            "initialize",
            {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "Joe", "version": "1.0"}},
        )
        if init_resp:
            self._notify(proc, "notifications/initialized", {})
        return proc

    def _notify(self, proc: subprocess.Popen, method: str, params: dict | None = None) -> None:
        if proc.stdin is None:
            return
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        try:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            log.debug("MCP notify failed for %s", method)

    def _rpc(self, proc: subprocess.Popen, method: str, params: dict | None = None) -> dict:
        if proc.stdin is None or proc.stdout is None:
            return {}
        out_q = self._stdout_queues.get(proc.pid)
        if out_q is None:
            return {}
        self._req_id += 1
        req_id = self._req_id
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        try:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            log.warning("MCP stdin write failed for %s: %s", method, exc)
            return {}

        for _ in range(32):
            try:
                line = out_q.get(timeout=self._rpc_timeout_s)
            except queue.Empty:
                log.warning("MCP RPC %s timed out after %.1fs", method, self._rpc_timeout_s)
                return {}
            if line is None:
                return {}
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                log.warning("MCP RPC %s error: %s", method, msg["error"])
                return {}
            return msg
        return {}

    def list_tools(self, server_name: str) -> list[dict]:
        with self._lock:
            proc = self._ensure_server(server_name)
            if proc is None:
                return []
            resp = self._rpc(proc, "tools/list", {})
            return list((resp.get("result") or {}).get("tools") or [])

    def call_tool(self, server_name: str, tool_name: str, arguments: dict | None = None) -> str:
        with self._lock:
            proc = self._ensure_server(server_name)
            if proc is None:
                return f"MCP server '{server_name}' is not configured."
            resp = self._rpc(proc, "tools/call", {"name": tool_name, "arguments": arguments or {}})
            self.guard.mark_tainted()
            result = resp.get("result") or {}
            content = result.get("content") or []
            texts = [str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("text")]
            return "\n".join(texts).strip() or json.dumps(result)

    def shutdown(self) -> None:
        with self._lock:
            for proc in self._procs.values():
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        proc.kill()
                    except OSError:
                        pass
            self._procs.clear()
            self._stdout_queues.clear()
