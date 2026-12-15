"""Read-only defensive digital forensics toolkit with HTML/JSON reporting & integrity hashes."""

from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests

from joe.actions.base import ActionContext, ActionResult
from joe.actions.read_file import resolve_target_file
from joe.core.config import Config, expand
from joe.core.keys import GeminiKeyPool
from joe.core.usage import UsageTracker, format_key_label

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

_MAGIC_SIGNATURES: tuple[tuple[bytes, str, set[str]], ...] = (
    (b"\x89PNG\r\n\x1a\n", "PNG image", {".png"}),
    (b"\xff\xd8\xff", "JPEG image", {".jpg", ".jpeg"}),
    (b"%PDF-", "PDF document", {".pdf"}),
    (b"PK\x03\x04", "ZIP / Office / JAR archive", {".zip", ".docx", ".xlsx", ".pptx", ".jar", ".apk"}),
    (b"MZ", "Windows PE executable", {".exe", ".dll", ".sys"}),
    (b"\x7fELF", "ELF binary", {".elf", ".so", ""}),
    (b"ID3", "MP3 audio", {".mp3"}),
    (b"RIFF", "RIFF (WAV/AVI/WEBP)", {".wav", ".avi", ".webp"}),
)

_SUSPICIOUS_APIS: frozenset[str] = frozenset({
    "VirtualAllocEx",
    "WriteProcessMemory",
    "CreateRemoteThread",
    "NtUnmapViewOfSection",
    "SetWindowsHookEx",
    "URLDownloadToFile",
    "ShellExecute",
    "WinExec",
    "IsDebuggerPresent",
    "CryptEncrypt",
})


@dataclass(frozen=True)
class HashLookupPlan:
    """Deferred VirusTotal hash-only reputation lookup (never uploads files, asks first)."""

    sha256: str
    label: str


def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = Counter(data)
    total = len(data)
    return -sum((c / total) * math.log2(c / total) for c in counts.values())


def detect_magic(head: bytes, suffix: str) -> tuple[str, bool]:
    for sig, label, exts in _MAGIC_SIGNATURES:
        if head.startswith(sig):
            mismatch = bool(suffix) and suffix.lower() not in exts
            return label, mismatch
    return "Unknown / Plaintext", False


def _run_ps(script: str, timeout: float = 8.0) -> str:
    if sys.platform != "win32":
        return ""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            creationflags=_NO_WINDOW,
        )
        return (res.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _ps_quote(value: object) -> str:
    """Escape single quotes for safe interpolation inside single-quoted PowerShell literals."""
    return str(value).replace("'", "''")


def _read_head(path: Path, limit: int) -> bytes:
    with path.open("rb") as handle:
        return handle.read(limit)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def save_forensic_report(
    report: dict,
    kind: str,
    root: Path,
) -> tuple[Path, Path, str]:
    """Save a read-only forensic report as JSON + HTML with SHA-256 integrity hash."""
    out_dir = root / "logs" / "forensics"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_kind = re.sub(r"[^a-zA-Z0-9_-]", "_", kind)

    payload = {
        "mode": "READ-ONLY",
        "kind": kind,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data": report,
    }
    json_bytes = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(json_bytes).hexdigest()
    payload["integrity_sha256"] = digest

    json_path = out_dir / f"{stamp}_{safe_kind}.json"
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    html_path = out_dir / f"{stamp}_{safe_kind}.html"
    pretty_json = html.escape(json.dumps(payload["data"], indent=2, ensure_ascii=False))
    html_doc = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>Joe Forensics [{html.escape(kind)}]</title>"
        "<style>body{background:#09090d;color:#f5f2f4;font-family:Consolas,monospace;padding:20px;}"
        ".badge{display:inline-block;border:1px solid #ff3b4e;color:#ff3b4e;padding:2px 8px;border-radius:4px;font-size:12px;}"
        "pre{background:#141016;border:1px solid #3d1520;padding:14px;border-radius:8px;overflow:auto;}</style>"
        f"</head><body><h2>JOE DIGITAL FORENSICS // {html.escape(kind.upper())} "
        "<span class='badge'>READ-ONLY</span></h2>"
        f"<p>Generated: {html.escape(payload['generated_at'])}<br>"
        f"Report SHA-256: <code>{digest}</code></p>"
        f"<pre>{pretty_json}</pre></body></html>"
    )
    html_path.write_text(html_doc, encoding="utf-8")
    return json_path, html_path, digest


def explain_report_with_llm(report: dict, kind: str, config: Config) -> str:
    """Optionally explain a forensic report in plain English, tracking tokens under 'forensics'."""
    if not config.llm.enabled:
        return ""
    pool = GeminiKeyPool(config.root)
    candidates = pool.candidates(config.llm.model)
    if not candidates:
        return ""
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        return ""

    tracker = UsageTracker(config.root / "logs" / "joe.db")
    snippet = json.dumps(report, ensure_ascii=False)[:4000]
    prompt = (
        "Explain the following read-only defensive Windows forensic findings in 3-5 clear, "
        "plain-English sentences. Highlight anything suspicious or reassuring:\n"
        f"{snippet}"
    )
    for key_num, api_key in candidates:
        t0 = time.monotonic()
        try:
            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=config.llm.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    max_output_tokens=300,
                    http_options=types.HttpOptions(timeout=12_000),
                ),
            )
            pool.mark_success(key_num, config.llm.model)
            tracker.record_gemini(
                feature="forensics",
                action=f"explain_{kind}",
                model=config.llm.model,
                key_label=format_key_label(key_num, api_key),
                status="ok",
                latency_ms=int((time.monotonic() - t0) * 1000),
                response=resp,
            )
            return (resp.text or "").strip()
        except Exception as exc:
            reason = pool.mark_failure(key_num, exc, config.llm.model)
            tracker.record_gemini(
                feature="forensics",
                action=f"explain_{kind}",
                model=config.llm.model,
                key_label=format_key_label(key_num, api_key),
                status=reason,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
    return ""


# ── Forensic Modules (Read-Only) ────────────────────────────────────────────


def persistence_check() -> dict:
    """Inspect Run/RunOnce registry keys, Startup folders, scheduled tasks, and auto-start services."""
    startup_items: list[str] = []
    for folder in (
        Path(expand(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup")),
        Path(expand(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs\Startup")),
    ):
        if folder.is_dir():
            for child in folder.iterdir():
                if child.name.lower() != "desktop.ini":
                    startup_items.append(str(child))

    reg_raw = _run_ps(
        "@("
        "Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -ErrorAction SilentlyContinue; "
        "Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\RunOnce' -ErrorAction SilentlyContinue; "
        "Get-ItemProperty 'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -ErrorAction SilentlyContinue; "
        "Get-ItemProperty 'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\RunOnce' -ErrorAction SilentlyContinue"
        ") | ForEach-Object { $_.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object { \"$($_.Name)=$($_.Value)\" } }"
    )
    tasks_raw = _run_ps(
        "Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { $_.State -ne 'Disabled' } | "
        "Select-Object -First 20 TaskName, TaskPath | ForEach-Object { \"$($_.TaskPath)$($_.TaskName)\" }"
    )
    services_raw = _run_ps(
        "Get-CimInstance Win32_Service -Filter \"StartMode='Auto'\" -ErrorAction SilentlyContinue | "
        "Select-Object -First 25 Name, PathName | ForEach-Object { \"$($_.Name): $($_.PathName)\" }"
    )
    return {
        "registry_run": [line for line in reg_raw.splitlines() if line.strip()],
        "startup_folders": startup_items,
        "scheduled_tasks": [line for line in tasks_raw.splitlines() if line.strip()],
        "autostart_services": [line for line in services_raw.splitlines() if line.strip()],
    }


def process_audit() -> dict:
    """Audit running processes: path, parent, odd-location flags, signature check, and net connections."""
    findings: list[dict] = []
    odd_markers = ("\\temp\\", "\\appdata\\local\\temp", "\\users\\public\\")
    try:
        import psutil

        conn_by_pid: dict[int, list[str]] = defaultdict(list)
        try:
            for c in psutil.net_connections(kind="inet"):
                if c.pid and c.status == "ESTABLISHED" and c.raddr:
                    conn_by_pid[c.pid].append(f"{c.raddr.ip}:{c.raddr.port}")
        except Exception as exc:
            log.debug("Process net connections skipped: %s", exc)

        for proc in psutil.process_iter(["pid", "ppid", "name", "exe"]):
            info = proc.info
            exe = str(info.get("exe") or "")
            pid = int(info.get("pid") or 0)
            odd = any(m in exe.lower() for m in odd_markers) if exe else False
            conns = conn_by_pid.get(pid, [])
            if odd or conns:
                findings.append({
                    "pid": pid,
                    "ppid": info.get("ppid"),
                    "name": info.get("name"),
                    "exe": exe,
                    "odd_location": odd,
                    "connections": conns[:5],
                })
    except ImportError:
        pass
    return {"flagged_or_connected_processes": findings[:40]}


def analyze_pe(path: Path) -> dict:
    """Pure-Python read-only PE header, section entropy, and suspicious import scanner."""
    data = _read_head(path, 16 * 1024 * 1024)
    if len(data) < 64 or not data.startswith(b"MZ"):
        return {"error": "Not a valid PE (MZ) file."}
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_offset + 24 > len(data) or data[pe_offset : pe_offset + 4] != b"PE\x00\x00":
        return {"error": "Invalid PE signature."}

    machine, num_sections, timestamp_raw, _, _, opt_size, _ = struct.unpack_from(
        "<HHIIIHH", data, pe_offset + 4
    )
    if timestamp_raw:
        try:
            compile_time = datetime.fromtimestamp(timestamp_raw).strftime("%Y-%m-%d %H:%M:%S")
        except (OSError, OverflowError, ValueError):
            compile_time = f"0x{timestamp_raw:08x} (invalid)"
    else:
        compile_time = "0"
    sec_table_off = pe_offset + 24 + opt_size
    sections: list[dict] = []
    for i in range(min(num_sections, 32)):
        off = sec_table_off + i * 40
        if off + 40 > len(data):
            break
        sec_name = data[off : off + 8].split(b"\x00", 1)[0].decode("ascii", errors="ignore")
        raw_size, raw_ptr = struct.unpack_from("<II", data, off + 16)
        sec_bytes = data[raw_ptr : raw_ptr + min(raw_size, 512_000)] if raw_ptr < len(data) else b""
        sections.append({
            "name": sec_name,
            "size": raw_size,
            "entropy": round(shannon_entropy(sec_bytes), 3),
        })

    ascii_strings = {s.decode("ascii", errors="ignore") for s in re.findall(rb"[A-Za-z0-9_.]{4,40}", data[:512_000])}
    dlls = sorted(s for s in ascii_strings if s.lower().endswith(".dll"))[:20]
    suspicious_apis = sorted(api for api in _SUSPICIOUS_APIS if api in ascii_strings)
    sig_status = _run_ps(f"(Get-AuthenticodeSignature '{_ps_quote(path)}').Status") or "Unknown"

    return {
        "file": str(path),
        "machine": hex(machine),
        "compile_time": compile_time,
        "signature_status": sig_status,
        "sections": sections,
        "imported_dll_hints": dlls,
        "suspicious_api_hints": suspicious_apis,
    }


def collect_timeline(root_dirs: list[Path], hours: int = 24) -> dict:
    """Collect recent files (modified in last `hours`), USB history, DNS cache, and hosts file."""
    cutoff = time.time() - max(1, hours) * 3600
    recent_files: list[dict] = []
    for base in root_dirs[:4]:
        if not base.is_dir():
            continue
        try:
            for item in base.iterdir():
                if item.is_file():
                    st = item.stat()
                    if st.st_mtime >= cutoff:
                        recent_files.append({
                            "path": str(item),
                            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                            "size": st.st_size,
                        })
        except OSError:
            continue
    recent_files.sort(key=lambda x: x["modified"], reverse=True)

    usb_raw = _run_ps("Get-ChildItem 'HKLM:\\SYSTEM\\CurrentControlSet\\Enum\\USBSTOR' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty PSChildName")
    dns_raw = _run_ps("Get-DnsClientCache -ErrorAction SilentlyContinue | Select-Object -First 25 Entry, Data | ForEach-Object { \"$($_.Entry) -> $($_.Data)\" }")
    hosts_path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "etc" / "hosts"
    hosts_lines: list[str] = []
    if hosts_path.is_file():
        try:
            hosts_lines = [
                ln.strip()
                for ln in hosts_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
        except OSError:
            pass

    return {
        "window_hours": hours,
        "recent_files": recent_files[:30],
        "usb_history": [ln for ln in usb_raw.splitlines() if ln.strip()],
        "dns_cache": [ln for ln in dns_raw.splitlines() if ln.strip()],
        "hosts_custom_entries": hosts_lines,
    }


def event_log_summary() -> dict:
    """Summarize Security 4625 failed logins, System 7045 new services, and PowerShell 4104."""
    failed_4625 = _run_ps(
        "Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4625} -MaxEvents 10 -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.TimeCreated): $($_.Message -replace '\\s+',' ' | Select-Object -First 1)\" }"
    )
    svc_7045 = _run_ps(
        "Get-WinEvent -FilterHashtable @{LogName='System'; Id=7045} -MaxEvents 10 -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.TimeCreated): $($_.Message -replace '\\s+',' ')\" }"
    )
    ps_4104 = _run_ps(
        "Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-PowerShell/Operational'; Id=4104} -MaxEvents 10 -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.TimeCreated): $($_.Message.Substring(0, [Math]::Min(120, $_.Message.Length)))\" }"
    )
    note = "" if failed_4625 else "Security log (4625) may require Administrator privileges."
    return {
        "failed_logins_4625": [ln[:160] for ln in failed_4625.splitlines() if ln.strip()],
        "new_services_7045": [ln[:160] for ln in svc_7045.splitlines() if ln.strip()],
        "powershell_4104": [ln[:160] for ln in ps_4104.splitlines() if ln.strip()],
        "note": note,
    }


def folder_sweep(folder: Path) -> dict:
    """Read-only sweep of a folder: hidden files, duplicate SHA-256 hashes, extension spoofing, and ADS."""
    if not folder.is_dir():
        return {"error": f"Folder not found: {folder}"}
    hidden: list[str] = []
    by_hash: dict[str, list[str]] = defaultdict(list)
    spoofed: list[dict] = []

    for item in list(folder.iterdir())[:200]:
        if not item.is_file():
            continue
        if item.name.startswith("."):
            hidden.append(item.name)
        elif sys.platform == "win32":
            try:
                import stat

                attrs = item.stat().st_file_attributes  # type: ignore[attr-defined]
                if attrs & stat.FILE_ATTRIBUTE_HIDDEN:
                    hidden.append(item.name)
            except Exception as exc:
                log.debug("Hidden attribute check skipped: %s", exc)
        try:
            by_hash[_sha256_file(item)].append(item.name)
            head = _read_head(item, 16)
            label, mismatch = detect_magic(head, item.suffix)
            if mismatch:
                spoofed.append({"file": item.name, "actual_magic": label})
        except OSError:
            continue

    duplicates = [names for names in by_hash.values() if len(names) > 1]
    ads_raw = _run_ps(
        f"Get-ChildItem -LiteralPath '{_ps_quote(folder)}' -File -ErrorAction SilentlyContinue | "
        "ForEach-Object { Get-Item -LiteralPath $_.FullName -Stream * -ErrorAction SilentlyContinue } | "
        "Where-Object { $_.Stream -ne ':$DATA' } | ForEach-Object { \"$($_.FileName):$($_.Stream)\" }"
    )
    return {
        "folder": str(folder),
        "hidden_files": hidden,
        "duplicates": duplicates,
        "extension_spoofing": spoofed,
        "alternate_data_streams": [ln for ln in ads_raw.splitlines() if ln.strip()],
    }


def execute_hash_lookup(plan: HashLookupPlan) -> ActionResult:
    """Query VirusTotal API v3 using ONLY the SHA-256 hash (never uploads files)."""
    vt_key = os.environ.get("VIRUSTOTAL_API_KEY", "").strip()
    if not vt_key:
        return ActionResult.failure("VIRUSTOTAL_API_KEY is not set in .env.")
    try:
        resp = requests.get(
            f"https://www.virustotal.com/api/v3/files/{plan.sha256}",
            headers={"x-apikey": vt_key},
            timeout=10,
        )
        if resp.status_code == 404:
            return ActionResult.success(f"VirusTotal: hash {plan.sha256[:16]}... has no record.")
        if resp.status_code != 200:
            return ActionResult.failure(f"VirusTotal returned HTTP {resp.status_code}.")
        stats = resp.json().get("data", {}).get("attributes", {}).get("last_analysis_stats", {})
        return ActionResult.success(
            f"VirusTotal ({plan.label}): malicious={stats.get('malicious', 0)}, "
            f"suspicious={stats.get('suspicious', 0)}, harmless={stats.get('harmless', 0)}."
        )
    except requests.RequestException as exc:
        return ActionResult.failure(f"VirusTotal lookup failed: {exc}")


def _network_forensics() -> ActionResult:
    try:
        import psutil

        conns = psutil.net_connections(kind="inet")
        established = [c for c in conns if c.status == "ESTABLISHED"]
        listening = [c for c in conns if c.status == "LISTEN"]
        lines = [f"[READ-ONLY] Network Forensics: {len(established)} established, {len(listening)} listening sockets"]
        for c in established[:12]:
            proc_name = "?"
            if c.pid:
                try:
                    proc_name = psutil.Process(c.pid).name()
                except Exception:
                    proc_name = "?"
            if c.raddr:
                try:
                    scope = "LAN" if ipaddress.ip_address(c.raddr.ip).is_private else "PUBLIC"
                except ValueError:
                    scope = "EXT"
                raddr = f"{c.raddr.ip}:{c.raddr.port} [{scope}]"
            else:
                raddr = "-"
            lines.append(f"  ESTAB {proc_name}(pid={c.pid}) {c.laddr.ip}:{c.laddr.port} -> {raddr}")
        return ActionResult.success("\n".join(lines))
    except Exception as exc:
        return ActionResult.failure(f"Network forensics failed: {exc}")


def browser_forensics(downloads_dir: Path | None = None) -> dict:
    """Read-only copy of Chrome/Edge History & Downloads + NTFS Zone.Identifier MOTW URLs."""
    browsers: dict[str, Path] = {
        "chrome": Path(expand(r"%LOCALAPPDATA%\Google\Chrome\User Data\Default\History")),
        "edge": Path(expand(r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\History")),
    }
    history_rows: list[dict] = []
    download_rows: list[dict] = []
    for name, db_path in browsers.items():
        if not db_path.is_file():
            continue
        fd, tmp_name = tempfile.mkstemp(suffix=".db", prefix=f"joe_{name}_")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            shutil.copy2(db_path, tmp_path)
            conn = sqlite3.connect(str(tmp_path), timeout=3.0)
            try:
                for url, title, _visits in conn.execute(
                    "SELECT url, title, visit_count FROM urls ORDER BY last_visit_time DESC LIMIT 15"
                ):
                    history_rows.append({"browser": name, "url": str(url)[:180], "title": str(title or "")[:80]})
                for target, tab_url, total_bytes in conn.execute(
                    "SELECT target_path, tab_url, total_bytes FROM downloads ORDER BY start_time DESC LIMIT 15"
                ):
                    download_rows.append({
                        "browser": name,
                        "file": str(target),
                        "source_url": str(tab_url or "")[:180],
                        "bytes": int(total_bytes or 0),
                    })
            finally:
                conn.close()
        except Exception as exc:
            log.debug("Browser history copy/read skipped for %s: %s", name, exc)
        finally:
            tmp_path.unlink(missing_ok=True)

    motw_entries: list[str] = []
    if downloads_dir and downloads_dir.is_dir():
        motw_raw = _run_ps(
            f"Get-ChildItem -LiteralPath '{_ps_quote(downloads_dir)}' -File -ErrorAction SilentlyContinue | "
            "Select-Object -First 30 | ForEach-Object { "
            "$z = Get-Content -LiteralPath $_.FullName -Stream Zone.Identifier -ErrorAction SilentlyContinue; "
            "if ($z) { \"$($_.Name): \" + (($z | Where-Object { $_ -match 'HostUrl|ReferrerUrl' }) -join ' | ') } }"
        )
        motw_entries = [ln for ln in motw_raw.splitlines() if ln.strip()]

    return {
        "recent_urls": history_rows[:25],
        "browser_downloads": download_rows[:25],
        "zone_identifier_motw": motw_entries[:25],
    }


def execution_artifacts() -> dict:
    """Read-only inspection of Windows Prefetch & Explorer RunMRU execution evidence."""
    prefetch_files: list[dict] = []
    pf_dir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Prefetch"
    note = ""
    if pf_dir.is_dir():
        try:
            items = sorted(pf_dir.glob("*.pf"), key=lambda p: p.stat().st_mtime, reverse=True)[:25]
            for pf in items:
                st = pf.stat()
                prefetch_files.append({
                    "name": pf.name,
                    "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                })
        except OSError:
            note = "Prefetch folder requires Administrator privileges."
    else:
        note = "Prefetch directory not present."

    mru_raw = _run_ps(
        "Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\RunMRU' -ErrorAction SilentlyContinue | "
        "ForEach-Object { $_.PSObject.Properties | Where-Object { $_.Name -match '^[a-z]$' } | ForEach-Object { \"$($_.Name): $($_.Value)\" } }"
    )
    return {
        "prefetch": prefetch_files,
        "run_mru": [ln for ln in mru_raw.splitlines() if ln.strip()],
        "note": note,
    }


def extract_iocs(path: Path) -> dict:
    """Extract URLs, IPv4 addresses, emails, registry keys, and base64-like blobs from a file."""
    raw = _read_head(path, 8 * 1024 * 1024)
    text = raw.decode("utf-8", errors="ignore")
    urls = sorted(set(re.findall(r"https?://[^\s\"'<>]{4,120}", text)))[:25]
    ips = sorted(set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text)))[:25]
    emails = sorted(set(re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)))[:20]
    reg_keys = sorted(set(re.findall(r"\b(?:HKCU|HKLM|HKEY_CURRENT_USER|HKEY_LOCAL_MACHINE)\\[^\s\"']{4,100}", text)))[:20]
    b64_blobs = sorted(set(re.findall(r"\b[A-Za-z0-9+/]{40,}={0,2}\b", text)))[:10]
    return {
        "file": str(path),
        "urls": urls,
        "ipv4": ips,
        "emails": emails,
        "registry_paths": reg_keys,
        "base64_candidates": [b[:60] + ("..." if len(b) > 60 else "") for b in b64_blobs],
    }


def recent_shortcuts() -> dict:
    """Inspect .lnk shortcut targets in Windows Recent folder."""
    raw = _run_ps(
        "$sh = New-Object -ComObject WScript.Shell; "
        "Get-ChildItem \"$env:APPDATA\\Microsoft\\Windows\\Recent\\*.lnk\" -ErrorAction SilentlyContinue | "
        "Sort-Object LastWriteTime -Descending | Select-Object -First 20 | ForEach-Object { "
        "$t = try { $sh.CreateShortcut($_.FullName).TargetPath } catch { '' }; "
        "\"$($_.LastWriteTime.ToString('yyyy-MM-dd HH:mm')) | $($_.BaseName) -> $t\" }"
    )
    return {"recent_shortcuts": [ln for ln in raw.splitlines() if ln.strip()]}


def defender_audit() -> dict:
    """Read-only Windows Defender status, exclusions, and recent threat detections."""
    status_raw = _run_ps(
        "$s = Get-MpComputerStatus -ErrorAction SilentlyContinue; "
        "if ($s) { \"RTP=$($s.RealTimeProtectionEnabled) | Tamper=$($s.IsTamperProtected) | Sig=$($s.AntivirusSignatureLastUpdated)\" }"
    )
    excl_raw = _run_ps(
        "$p = Get-MpPreference -ErrorAction SilentlyContinue; "
        "if ($p) { "
        "@($p.ExclusionPath | ForEach-Object { \"Path: $_\" }) + "
        "@($p.ExclusionExtension | ForEach-Object { \"Ext: $_\" }) + "
        "@($p.ExclusionProcess | ForEach-Object { \"Proc: $_\" }) }"
    )
    threats_raw = _run_ps(
        "Get-MpThreatDetection -ErrorAction SilentlyContinue | Select-Object -First 15 | "
        "ForEach-Object { \"$($_.InitialDetectionTime) | ThreatID=$($_.ThreatID) | $($_.Resources -join ', ')\" }"
    )
    return {
        "status": status_raw or "Unavailable",
        "exclusions": [ln for ln in excl_raw.splitlines() if ln.strip()][:40],
        "recent_threats": [ln for ln in threats_raw.splitlines() if ln.strip()][:15],
    }


def services_audit() -> dict:
    """Read-only audit of Windows services with unquoted paths or user-writable locations."""
    raw = _run_ps(
        "Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | "
        "Where-Object { $_.PathName } | ForEach-Object { "
        "\"$($_.State) | $($_.Name) | $($_.PathName)\" }"
    )
    suspicious: list[str] = []
    unquoted: list[str] = []
    for ln in raw.splitlines():
        parts = ln.split(" | ", 2)
        if len(parts) < 3:
            continue
        path_str = parts[2].strip()
        low_p = path_str.lower()
        if any(seg in low_p for seg in ("\\appdata\\", "\\temp\\", "\\users\\public\\", "\\programdata\\")):
            suspicious.append(ln)
        if not path_str.startswith('"') and " " in path_str.split(".exe", 1)[0]:
            unquoted.append(ln)
    return {
        "suspicious_path_services": suspicious[:30],
        "unquoted_service_paths": unquoted[:20],
        "total_services_scanned": len(raw.splitlines()),
    }


def extensions_audit() -> dict:
    """Read-only inventory of Chromium browser extensions and high-privilege manifest permissions."""
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    roots = [
        ("Chrome", local_app / "Google" / "Chrome" / "User Data" / "Default" / "Extensions"),
        ("Edge", local_app / "Microsoft" / "Edge" / "User Data" / "Default" / "Extensions"),
        ("Brave", local_app / "BraveSoftware" / "Brave-Browser" / "User Data" / "Default" / "Extensions"),
    ]
    risky_perms = {"<all_urls>", "webRequest", "webRequestBlocking", "nativeMessaging", "cookies", "debugger"}
    found: list[dict] = []
    for browser, ext_dir in roots:
        if not ext_dir.is_dir():
            continue
        for ext_id_dir in ext_dir.iterdir():
            if not ext_id_dir.is_dir():
                continue
            for manifest in ext_id_dir.glob("*/manifest.json"):
                try:
                    data = json.loads(manifest.read_text(encoding="utf-8", errors="ignore"))
                    perms = set(str(p) for p in (data.get("permissions") or []) + (data.get("host_permissions") or []))
                    flagged = sorted(perms & risky_perms)
                    found.append({
                        "browser": browser,
                        "id": ext_id_dir.name,
                        "name": str(data.get("name", ext_id_dir.name))[:60],
                        "version": str(data.get("version", "")),
                        "flagged_permissions": flagged,
                    })
                except (OSError, json.JSONDecodeError):
                    continue
                break
    return {"extensions": found[:40], "flagged_count": sum(1 for e in found if e["flagged_permissions"])}


def ps_history_audit() -> dict:
    """Read-only scan of PowerShell PSReadLine ConsoleHost_history.txt for risky patterns."""
    hist_path = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "PowerShell" / "PSReadLine" / "ConsoleHost_history.txt"
    if not hist_path.is_file():
        return {"history_file": str(hist_path), "total_lines": 0, "flagged_commands": []}
    try:
        lines = hist_path.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
    except OSError:
        return {"history_file": str(hist_path), "total_lines": 0, "flagged_commands": []}
    pattern = re.compile(r"(?i)(-enc\b|-encodedcommand|invoke-expression|\biex\b|downloadstring|net\.webclient|irm\s+http|bypass|hidden)")
    flagged = [ln[:180] for ln in lines if pattern.search(ln)]
    return {"history_file": str(hist_path), "total_lines": len(lines), "flagged_commands": flagged[-30:]}


def hosts_proxy_audit() -> dict:
    """Read-only inspection of Windows hosts file, WinINET proxy, and active DNS servers."""
    hosts_path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "etc" / "hosts"
    custom_hosts: list[str] = []
    if hosts_path.is_file():
        try:
            for ln in hosts_path.read_text(encoding="utf-8", errors="replace").splitlines():
                s = ln.strip()
                if s and not s.startswith("#"):
                    custom_hosts.append(s[:120])
        except OSError:
            pass
    proxy_raw = _run_ps(
        "$p = Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings' -ErrorAction SilentlyContinue; "
        "if ($p) { \"ProxyEnable=$($p.ProxyEnable) | ProxyServer=$($p.ProxyServer) | AutoConfigURL=$($p.AutoConfigURL)\" }"
    )
    dns_raw = _run_ps(
        "Get-DnsClientServerAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "Where-Object { $_.ServerAddresses } | ForEach-Object { \"$($_.InterfaceAlias): $($_.ServerAddresses -join ', ')\" }"
    )
    return {
        "custom_hosts_entries": custom_hosts[:40],
        "wininet_proxy": proxy_raw or "None",
        "dns_servers": [ln for ln in dns_raw.splitlines() if ln.strip()][:15],
    }


def ports_firewall_audit() -> dict:
    """Read-only audit of listening TCP/UDP ports and inbound allow firewall rules."""
    listening: list[str] = []
    try:
        import psutil

        for c in psutil.net_connections(kind="inet"):
            if c.status == "LISTEN" and c.laddr:
                pname = "?"
                if c.pid:
                    try:
                        pname = psutil.Process(c.pid).name()
                    except Exception:
                        pass
                listening.append(f"{pname}(pid={c.pid}) {c.laddr.ip}:{c.laddr.port}")
    except ImportError:
        pass
    fw_raw = _run_ps(
        "Get-NetFirewallRule -Direction Inbound -Action Allow -Enabled True -ErrorAction SilentlyContinue | "
        "Select-Object -First 20 | ForEach-Object { \"$($_.DisplayName) [$($_.Profile)]\" }"
    )
    return {
        "listening_ports": sorted(set(listening))[:40],
        "inbound_allow_rules": [ln for ln in fw_raw.splitlines() if ln.strip()],
    }


def accounts_audit() -> dict:
    """Read-only audit of local user accounts, Administrators group, and active sessions."""
    users_raw = _run_ps(
        "Get-LocalUser -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.Name) | Enabled=$($_.Enabled) | LastLogon=$($_.LastLogon)\" }"
    )
    admins_raw = _run_ps(
        "Get-LocalGroupMember -Group 'Administrators' -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.ObjectClass): $($_.Name)\" }"
    )
    sessions_raw = _run_ps("query user 2>$null")
    return {
        "local_users": [ln for ln in users_raw.splitlines() if ln.strip()],
        "administrators": [ln for ln in admins_raw.splitlines() if ln.strip()],
        "active_sessions": [ln for ln in sessions_raw.splitlines() if ln.strip()],
    }


def usb_device_audit() -> dict:
    """Read-only USBSTOR registry history and currently mounted logical drives."""
    usbstor_raw = _run_ps(
        "Get-ChildItem 'HKLM:\\SYSTEM\\CurrentControlSet\\Enum\\USBSTOR' -ErrorAction SilentlyContinue | "
        "ForEach-Object { $dev = $_.PSChildName; Get-ChildItem $_.PSPath -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$dev | Serial=$($_.PSChildName)\" } }"
    )
    drives_raw = _run_ps(
        "Get-CimInstance Win32_LogicalDisk -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.DeviceID) ($($_.DriveType)) $($_.VolumeName) [$($_.FileSystem)]\" }"
    )
    return {
        "usbstor_history": [ln for ln in usbstor_raw.splitlines() if ln.strip()][:35],
        "logical_drives": [ln for ln in drives_raw.splitlines() if ln.strip()],
    }


def wmi_persistence_audit() -> dict:
    """Read-only check for fileless WMI Event Subscription persistence in root\\subscription."""
    filters = _run_ps(
        "Get-CimInstance -Namespace root\\subscription -ClassName __EventFilter -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.Name): $($_.Query)\" }"
    )
    consumers = _run_ps(
        "Get-CimInstance -Namespace root\\subscription -ClassName CommandLineEventConsumer -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.Name): $($_.CommandLineTemplate)\" }"
    )
    bindings = _run_ps(
        "Get-CimInstance -Namespace root\\subscription -ClassName __FilterToConsumerBinding -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.Filter) -> $($_.Consumer)\" }"
    )
    return {
        "event_filters": [ln for ln in filters.splitlines() if ln.strip()],
        "commandline_consumers": [ln for ln in consumers.splitlines() if ln.strip()],
        "bindings": [ln for ln in bindings.splitlines() if ln.strip()],
    }


def temp_triage_audit() -> dict:
    """Read-only triage of %TEMP% and C:\\Users\\Public for executables and scripts."""
    risky_exts = {".exe", ".dll", ".ps1", ".vbs", ".bat", ".cmd", ".hta", ".js", ".jse", ".scr"}
    dirs = [Path(tempfile.gettempdir()), Path(r"C:\Users\Public")]
    findings: list[dict] = []
    for root in dirs:
        if not root.is_dir():
            continue
        try:
            for item in root.iterdir():
                if item.is_file() and item.suffix.lower() in risky_exts:
                    findings.append({"folder": str(root), "name": item.name, "size": item.stat().st_size})
                    if len(findings) >= 40:
                        break
        except OSError:
            continue
    return {"risky_temp_or_public_files": findings}


_NAMED_AUDITS = frozenset({
    "defender audit", "services audit", "browser extensions", "powershell history",
    "hosts check", "ports firewall", "accounts audit", "usb history",
    "wmi persistence", "temp triage",
})


def run(argument: str, ctx: ActionContext) -> ActionResult:
    arg = (argument or "").strip()
    low = arg.lower()
    want_explain = "explain" in low

    clean_target = re.sub(r"(?i)\bexplain\b", "", arg).strip()
    # Exact audit requests have no file operand. Keep explicit paths on the
    # ordinary file resolution path even if their names contain audit terms.
    direct_file = None
    if clean_target and clean_target.casefold() not in _NAMED_AUDITS:
        direct_file = resolve_target_file(clean_target, ctx)
    is_explicit_scan = any(
        w in low
        for w in (
            "audit",
            "check",
            "sweep",
            "timeline",
            "event log",
            "browser forensics",
            "execution artifact",
            "extract ioc",
            "virustotal",
            "reputation",
        )
    )
    if direct_file is None or is_explicit_scan:
        if any(w in low for w in ("defender", "exclusions", "antivirus")):
            data = defender_audit()
            j_path, h_path, digest = save_forensic_report(data, "defender", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] Defender: {data['status']} ({len(data['exclusions'])} exclusions, {len(data['recent_threats'])} threats). Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if any(w in low for w in ("services audit", "service audit", "unquoted service", "services")):
            data = services_audit()
            j_path, h_path, digest = save_forensic_report(data, "services", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] Services audit: {len(data['suspicious_path_services'])} user-path, {len(data['unquoted_service_paths'])} unquoted. Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if any(w in low for w in ("extension", "extensions")):
            data = extensions_audit()
            j_path, h_path, digest = save_forensic_report(data, "extensions", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] Browser extensions: {len(data['extensions'])} found ({data['flagged_count']} high-privilege). Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if any(w in low for w in ("powershell history", "ps history", "consolehost")):
            data = ps_history_audit()
            j_path, h_path, digest = save_forensic_report(data, "ps_history", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] PowerShell history: {data['total_lines']} lines, {len(data['flagged_commands'])} flagged. Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if any(w in low for w in ("hosts", "proxy", "dns hijack")):
            data = hosts_proxy_audit()
            j_path, h_path, digest = save_forensic_report(data, "hosts_proxy", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] Hosts & Proxy: {len(data['custom_hosts_entries'])} hosts entries, {len(data['dns_servers'])} DNS interfaces. Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if any(w in low for w in ("firewall", "open ports", "listening ports")):
            data = ports_firewall_audit()
            j_path, h_path, digest = save_forensic_report(data, "ports_firewall", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] Ports & Firewall: {len(data['listening_ports'])} listening, {len(data['inbound_allow_rules'])} inbound rules. Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if any(w in low for w in ("account", "accounts", "admins", "rdp", "logon")):
            data = accounts_audit()
            j_path, h_path, digest = save_forensic_report(data, "accounts", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] Accounts: {len(data['local_users'])} users, {len(data['administrators'])} admins. Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if any(w in low for w in ("usb history", "usbstor", "usb device")):
            data = usb_device_audit()
            j_path, h_path, digest = save_forensic_report(data, "usb_devices", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] USB history: {len(data['usbstor_history'])} USBSTOR entries, {len(data['logical_drives'])} drives. Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if "wmi" in low:
            data = wmi_persistence_audit()
            j_path, h_path, digest = save_forensic_report(data, "wmi_persistence", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] WMI persistence: {len(data['event_filters'])} filters, {len(data['commandline_consumers'])} consumers. Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )
        if any(w in low for w in ("temp triage", "public triage", "temp executables")):
            data = temp_triage_audit()
            j_path, h_path, digest = save_forensic_report(data, "temp_triage", ctx.config.root)
            return ActionResult.success(
                f"[READ-ONLY] Temp & Public triage: {len(data['risky_temp_or_public_files'])} executables/scripts. Saved {h_path.name} (SHA-256 {digest[:12]}...).",
                files=[h_path, j_path],
            )

        if not arg or any(w in low for w in ("network", "ports", "connections", "sockets")):
            return _network_forensics()

        if any(w in low for w in ("browser", "download history", "motw", "zone.identifier")):
            dl = Path(expand(r"%USERPROFILE%\Downloads"))
            data = browser_forensics(dl)
            j_path, h_path, digest = save_forensic_report(data, "browser", ctx.config.root)
            summary = (
                f"[READ-ONLY] Browser forensics: {len(data['recent_urls'])} URLs, "
                f"{len(data['browser_downloads'])} downloads, {len(data['zone_identifier_motw'])} MOTW tags. "
                f"Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            )
            return ActionResult.success(summary, files=[h_path, j_path])

        if any(w in low for w in ("execution", "prefetch", "runmru")):
            data = execution_artifacts()
            j_path, h_path, digest = save_forensic_report(data, "execution", ctx.config.root)
            summary = (
                f"[READ-ONLY] Execution artifacts: {len(data['prefetch'])} Prefetch entries, "
                f"{len(data['run_mru'])} RunMRU entries. Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            )
            if data.get("note"):
                summary += f" Note: {data['note']}"
            return ActionResult.success(summary, files=[h_path, j_path])

        if any(w in low for w in ("shortcut", "shortcuts", "lnk", "recentdocs")):
            data = recent_shortcuts()
            j_path, h_path, digest = save_forensic_report(data, "shortcuts", ctx.config.root)
            summary = (
                f"[READ-ONLY] Recent shortcuts: {len(data['recent_shortcuts'])} .lnk targets inspected. "
                f"Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            )
            return ActionResult.success(summary, files=[h_path, j_path])

        if low.startswith(("extract ioc", "iocs ", "ioc ")):
            target_str = re.sub(r"^(?:extract\s+iocs?|iocs?)\s+(?:from\s+|on\s+)?", "", arg, flags=re.IGNORECASE).strip()
            ioc_path = resolve_target_file(target_str, ctx) if target_str else None
            if ioc_path is None:
                return ActionResult.failure(f'Could not find "{target_str or arg}" for IOC extraction.')
            data = extract_iocs(ioc_path)
            j_path, h_path, digest = save_forensic_report(data, f"ioc_{ioc_path.stem}", ctx.config.root)
            summary = (
                f"[READ-ONLY] IOC scan ({ioc_path.name}): {len(data['urls'])} URLs, "
                f"{len(data['ipv4'])} IPs, {len(data['emails'])} emails, {len(data['registry_paths'])} reg keys. "
                f"Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            )
            return ActionResult.success(summary, files=[h_path, j_path])

        if any(w in low for w in ("persistence", "startup", "autorun", "scheduled task")):
            data = persistence_check()
            j_path, h_path, digest = save_forensic_report(data, "persistence", ctx.config.root)
            summary = (
                f"[READ-ONLY] Persistence check: {len(data['registry_run'])} Run keys, "
                f"{len(data['startup_folders'])} Startup items, {len(data['scheduled_tasks'])} tasks. "
                f"Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            )
            if want_explain:
                exp = explain_report_with_llm(data, "persistence", ctx.config)
                if exp:
                    summary += f"\n\nExplanation: {exp}"
            return ActionResult.success(summary, files=[h_path, j_path])

        if any(w in low for w in ("process", "processes", "process audit")):
            data = process_audit()
            j_path, h_path, digest = save_forensic_report(data, "processes", ctx.config.root)
            cnt = len(data["flagged_or_connected_processes"])
            summary = f"[READ-ONLY] Process audit: {cnt} connected/odd-location processes. Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            if want_explain:
                exp = explain_report_with_llm(data, "processes", ctx.config)
                if exp:
                    summary += f"\n\nExplanation: {exp}"
            return ActionResult.success(summary, files=[h_path, j_path])

        if any(w in low for w in ("timeline", "usb", "dns", "hosts")):
            data = collect_timeline(ctx.config.resolved_search_dirs(), hours=24)
            j_path, h_path, digest = save_forensic_report(data, "timeline", ctx.config.root)
            summary = (
                f"[READ-ONLY] Timeline: {len(data['recent_files'])} recent files, "
                f"{len(data['usb_history'])} USB entries, {len(data['dns_cache'])} DNS entries. "
                f"Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            )
            return ActionResult.success(summary, files=[h_path, j_path])

        if any(w in low for w in ("event", "events", "4625", "7045", "4104")):
            data = event_log_summary()
            j_path, h_path, digest = save_forensic_report(data, "events", ctx.config.root)
            summary = (
                f"[READ-ONLY] Event Log: {len(data['failed_logins_4625'])} failed logins, "
                f"{len(data['new_services_7045'])} new services, {len(data['powershell_4104'])} PS blocks. "
                f"Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            )
            if data.get("note"):
                summary += f" Note: {data['note']}"
            return ActionResult.success(summary, files=[h_path, j_path])

        if any(w in low for w in ("sweep", "duplicates", "spoof", "ads", "hidden")):
            target_dir = ctx.config.resolved_search_dirs()[0] if ctx.config.resolved_search_dirs() else ctx.config.root
            for d in ctx.config.resolved_search_dirs():
                if d.name.lower() in low:
                    target_dir = d
                    break
            data = folder_sweep(target_dir)
            j_path, h_path, digest = save_forensic_report(data, "sweep", ctx.config.root)
            summary = (
                f"[READ-ONLY] Folder sweep ({target_dir.name}): {len(data.get('hidden_files', []))} hidden, "
                f"{len(data.get('duplicates', []))} duplicate groups, {len(data.get('extension_spoofing', []))} spoofed, "
                f"{len(data.get('alternate_data_streams', []))} ADS. Saved {h_path.name} (SHA-256 {digest[:12]}...)."
            )
            return ActionResult.success(summary, files=[h_path, j_path])

    if "virustotal" in low or "reputation" in low:
        m_hash = re.search(r"\b([a-fA-F0-9]{64})\b", arg)
        if m_hash:
            sha = m_hash.group(1).lower()
            return ActionResult.success(
                f"Confirm VirusTotal hash-only lookup for {sha[:16]}...?",
                plan=HashLookupPlan(sha256=sha, label=sha[:16]),
            )

    path: Path | None = direct_file
    if path is None:
        return ActionResult.failure(f'Could not find "{arg}" for forensic inspection.')

    # Sampling is appropriate for entropy, but evidence hashes and reputation
    # queries must cover every byte of the same file.
    md5_state = hashlib.md5(usedforsecurity=False)
    sha_state = hashlib.sha256()
    stat = path.stat()
    with path.open("rb") as stream:
        data = stream.read(262144)
        md5_state.update(data)
        sha_state.update(data)
        while chunk := stream.read(1024 * 1024):
            md5_state.update(chunk)
            sha_state.update(chunk)
    after = path.stat()
    if (stat.st_ino, stat.st_size, stat.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
        return ActionResult.failure("The file changed during inspection. Retry with a stable copy.")
    md5 = md5_state.hexdigest()
    sha256 = sha_state.hexdigest()
    ent = shannon_entropy(data[:262144])
    magic_label, mismatch = detect_magic(data[:16], path.suffix)

    if "virustotal" in low or "reputation" in low:
        return ActionResult.success(
            f"Confirm VirusTotal hash-only lookup for {path.name} ({sha256[:16]}...)?",
            plan=HashLookupPlan(sha256=sha256, label=path.name),
        )

    strings = re.findall(rb"[ -~]{6,}", data[:131072])
    sample_strings = [s.decode("ascii", errors="ignore") for s in strings[:5]]

    report_data: dict = {
        "file": path.name,
        "size": stat.st_size,
        "magic": magic_label,
        "extension_mismatch": mismatch,
        "entropy": round(ent, 3),
        "md5": md5,
        "sha256": sha256,
    }
    if path.suffix.lower() in {".exe", ".dll", ".sys"} or "pe" in low:
        report_data["pe"] = analyze_pe(path)

    j_path, h_path, digest = save_forensic_report(report_data, f"file_{path.stem}", ctx.config.root)
    lines = [
        f"[READ-ONLY] Forensic Report: {path.name} ({stat.st_size:,} bytes)",
        f"Magic Signature: {magic_label}" + (" [EXTENSION MISMATCH!]" if mismatch else ""),
        f"Entropy (0-8): {ent:.3f}" + (" (packed/encrypted)" if ent > 7.2 else ""),
        f"MD5:    {md5}",
        f"SHA256: {sha256}",
        f"MACB: M={datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')} | C={datetime.fromtimestamp(stat.st_ctime).strftime('%Y-%m-%d %H:%M:%S')}",
        f"Saved Report: {h_path.name} (Integrity SHA-256: {digest[:12]}...)",
    ]
    if "pe" in report_data and "error" not in report_data["pe"]:
        pe = report_data["pe"]
        lines.append(f"PE: compile={pe['compile_time']} sig={pe['signature_status']} suspicious_apis={pe['suspicious_api_hints']}")
    if sample_strings:
        lines.append("Sample ASCII strings: " + " | ".join(s[:40] for s in sample_strings))
    if want_explain:
        exp = explain_report_with_llm(report_data, "file", ctx.config)
        if exp:
            lines.append(f"Explanation: {exp}")
    return ActionResult.success("\n".join(lines), files=[h_path, j_path])
