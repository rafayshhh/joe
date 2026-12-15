"""Developer productivity actions: VS Code, terminal, and system status."""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import socket
import subprocess
from pathlib import Path

from joe.actions.base import ActionContext, ActionResult
from joe.actions.open_folder import resolve_folder
from joe.actions.read_file import resolve_target_file
from joe.core.config import expand

log = logging.getLogger(__name__)


def _find_vscode_executable() -> str | None:
    cmd = shutil.which("code") or shutil.which("code.cmd")
    if cmd:
        return cmd
    for candidate in (
        Path(expand(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe")),
        Path(r"C:\Program Files\Microsoft VS Code\Code.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def run_vscode(argument: str, ctx: ActionContext) -> ActionResult:
    exe = _find_vscode_executable()
    if exe is None:
        return ActionResult.failure("VS Code ('code') was not found on PATH or standard install paths.")

    arg = (argument or "").strip()
    target: Path | None = None
    if arg:
        target = resolve_folder(arg, ctx) or resolve_target_file(arg, ctx)
        if target is None:
            return ActionResult.failure(f'Could not find project or file "{arg}" for VS Code.')

    cmd = [exe, str(target)] if target is not None else [exe]
    log.info("Launching VS Code: %s", cmd)
    try:
        subprocess.Popen(cmd)
    except OSError as exc:
        return ActionResult.failure(f"Could not launch VS Code: {exc}")
    label = target.name if target is not None else "VS Code"
    return ActionResult.success(f"Opened {label} in VS Code")


def run_terminal(argument: str, ctx: ActionContext) -> ActionResult:
    arg = (argument or "").strip()
    target = resolve_folder(arg, ctx) if arg else ctx.config.root
    if target is None:
        return ActionResult.failure(f'Could not find folder "{arg}" for terminal.')

    wt = shutil.which("wt") or shutil.which("wt.exe")
    if wt:
        cmd = [wt, "-d", str(target)]
    else:
        ps = shutil.which("powershell") or "powershell.exe"
        safe_target = str(target).replace("'", "''")
        cmd = [ps, "-NoExit", "-Command", f"Set-Location -LiteralPath '{safe_target}'"]

    log.info("Opening terminal in %s: %s", target, cmd)
    try:
        subprocess.Popen(cmd, cwd=str(target))
    except OSError as exc:
        return ActionResult.failure(f"Could not open terminal: {exc}")
    return ActionResult.success(f"Opened terminal in {target.name}")


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def _local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "offline"


def run_system_status(_argument: str, ctx: ActionContext) -> ActionResult:
    parts: list[str] = []

    if os.name == "nt":
        mem = _MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            total_gb = mem.ullTotalPhys / (1024**3)
            used_gb = (mem.ullTotalPhys - mem.ullAvailPhys) / (1024**3)
            parts.append(f"RAM {used_gb:.1f}/{total_gb:.1f} GB ({mem.dwMemoryLoad}%)")

        power = _SYSTEM_POWER_STATUS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
            pct = int(power.BatteryLifePercent)
            if 0 <= pct <= 100:
                plug = "plugged in" if power.ACLineStatus == 1 else "on battery"
                parts.append(f"Battery {pct}% ({plug})")

    usage = shutil.disk_usage(ctx.config.root)
    free_gb = usage.free / (1024**3)
    parts.append(f"Disk {free_gb:.0f} GB free")
    parts.append(f"IP {_local_ip()}")

    summary = " · ".join(parts)
    return ActionResult.success(summary)
