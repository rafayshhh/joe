"""Voice-triggered Windows computer control with fuzzy matching and risky-action confirmation."""

from __future__ import annotations

import ctypes
import logging
import re
import subprocess
import sys
from dataclasses import dataclass

from rapidfuzz import fuzz, process

from joe.actions.base import ActionContext, ActionResult

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

RISKY_KINDS: frozenset[str] = frozenset({
    "shutdown",
    "restart",
    "sleep_pc",
    "sign_out",
    "kill_process",
    "empty_recycle_bin",
})

_CONTROL_KEYWORDS: tuple[str, ...] = (
    "volume up",
    "volume down",
    "volume mute",
    "mute volume",
    "unmute volume",
    "set volume",
    "brightness up",
    "brightness down",
    "set brightness",
    "lock screen",
    "close window",
    "minimize window",
    "maximize window",
    "snap window left",
    "snap window right",
    "switch window",
    "scroll up",
    "scroll down",
    "battery status",
    "wifi on",
    "wifi off",
    "bluetooth on",
    "bluetooth off",
    "empty recycle bin",
    "shutdown pc",
    "restart pc",
    "sleep pc",
    "sign out",
)


@dataclass(frozen=True)
class RiskyActionPlan:
    """Deferred risky OS action requiring explicit UI or spoken confirmation."""

    kind: str
    target: str
    label: str


@dataclass(frozen=True)
class TimerPlan:
    """Non-blocking timer/alarm plan scheduled on the Qt UI thread."""

    seconds: int
    label: str


def _run_ps(script: str, timeout: float = 6.0) -> tuple[int, str]:
    if sys.platform != "win32":
        return 1, ""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            creationflags=_NO_WINDOW,
        )
        return res.returncode, (res.stdout or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("PowerShell control command failed: %s", exc)
        return 1, ""


def _tap_vk(vk: int, times: int = 1) -> None:
    if sys.platform != "win32":
        return
    u32 = ctypes.windll.user32
    for _ in range(max(1, times)):
        u32.keybd_event(vk, 0, 0, 0)
        u32.keybd_event(vk, 0, 2, 0)


def _send_hotkey(vk1: int, vk2: int) -> None:
    if sys.platform != "win32":
        return
    u32 = ctypes.windll.user32
    u32.keybd_event(vk1, 0, 0, 0)
    u32.keybd_event(vk2, 0, 0, 0)
    u32.keybd_event(vk2, 0, 2, 0)
    u32.keybd_event(vk1, 0, 2, 0)


def _parse_number(text: str) -> int | None:
    m = re.search(r"\b(\d{1,3})\b", text or "")
    if not m:
        return None
    return max(0, min(100, int(m.group(1))))


def _parse_timer_seconds(text: str) -> int:
    low = (text or "").lower()
    total = 0
    for val_str, unit in re.findall(r"(\d+)\s*(hour|hours|hr|hrs|minute|minutes|min|mins|second|seconds|sec|secs)", low):
        val = int(val_str)
        if unit.startswith(("hour", "hr")):
            total += val * 3600
        elif unit.startswith("min"):
            total += val * 60
        else:
            total += val
    if total > 0:
        return total
    m = re.search(r"\b(\d+)\b", low)
    return int(m.group(1)) * 60 if m else 60


def execute_risky_action(plan: RiskyActionPlan) -> ActionResult:
    """Execute a previously confirmed risky system control action."""
    log.info("system_control executing confirmed risky action: %s (%r)", plan.kind, plan.target)
    if plan.kind == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "5"], creationflags=_NO_WINDOW)
        return ActionResult.success("Shutting down in 5 seconds.")
    if plan.kind == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", "5"], creationflags=_NO_WINDOW)
        return ActionResult.success("Restarting in 5 seconds.")
    if plan.kind == "sign_out":
        if sys.platform == "win32":
            ctypes.windll.user32.ExitWindowsEx(0, 0)
        return ActionResult.success("Signing out.")
    if plan.kind == "sleep_pc":
        if sys.platform == "win32":
            ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
        return ActionResult.success("Putting PC to sleep.")
    if plan.kind == "empty_recycle_bin":
        code, _ = _run_ps("Clear-RecycleBin -Force -ErrorAction SilentlyContinue")
        return ActionResult.success("Recycle bin emptied.") if code == 0 else ActionResult.failure("Could not empty recycle bin.")
    if plan.kind == "kill_process":
        proc_name = re.sub(r"[^a-zA-Z0-9._-]", "", plan.target.removesuffix(".exe"))
        if not proc_name:
            return ActionResult.failure("No valid process name to close.")
        code, _ = _run_ps(f"Stop-Process -Name '{proc_name}' -Force -ErrorAction Stop")
        return ActionResult.success(f"Closed {proc_name}.") if code == 0 else ActionResult.failure(f"Could not close {proc_name}.")
    return ActionResult.failure("Unknown risky action.")


def run(argument: str, _ctx: ActionContext) -> ActionResult:
    """Dispatch a voice computer-control command with fuzzy matching."""
    raw = (argument or "").strip()
    low = raw.lower()
    if not low:
        return ActionResult.failure("What system control would you like me to run?")

    log.info("system_control requested: %r", raw)

    # Type text first so phrases like "type shutdown" are typed, not executed
    if low.startswith(("type ", "type text ")):
        text_to_type = raw[10:].strip() if low.startswith("type text ") else raw[5:].strip()
        if not text_to_type:
            return ActionResult.failure("What should I type?")
        from joe.voice.dictation import paste_text_to_focused_window

        paste_text_to_focused_window(text_to_type)
        return ActionResult.success(f"Typed: {text_to_type[:40]}")

    # Risky actions (always require confirmation)
    if any(w in low for w in ("shutdown", "shut down", "power off")):
        return ActionResult.success("Confirm shutting down your PC?", plan=RiskyActionPlan("shutdown", "", "Shut down PC"))
    if any(w in low for w in ("restart", "reboot")):
        return ActionResult.success("Confirm restarting your PC?", plan=RiskyActionPlan("restart", "", "Restart PC"))
    if any(w in low for w in ("sign out", "log off", "logoff")):
        return ActionResult.success("Confirm signing out?", plan=RiskyActionPlan("sign_out", "", "Sign out of Windows"))
    if "sleep pc" in low or "put pc to sleep" in low or "hibernate" in low:
        return ActionResult.success("Confirm putting PC to sleep?", plan=RiskyActionPlan("sleep_pc", "", "Put PC to sleep"))
    if "recycle bin" in low or "empty trash" in low:
        return ActionResult.success("Confirm emptying the Recycle Bin?", plan=RiskyActionPlan("empty_recycle_bin", "", "Empty Recycle Bin"))
    if low.startswith(("close app ", "kill ", "close program ", "quit app ")):
        target = low.split(" ", 2)[-1].strip() if " " in low else ""
        if low.startswith("kill "):
            target = low[5:].strip()
        if target:
            return ActionResult.success(
                f"Confirm closing {target}?",
                plan=RiskyActionPlan("kill_process", target, f"Close/kill {target}"),
            )

    # Timer / alarm
    if any(w in low for w in ("timer", "alarm")):
        secs = _parse_timer_seconds(low)
        label = f"{secs // 60}m {secs % 60}s" if secs >= 60 else f"{secs}s"
        return ActionResult.success(f"Timer set for {label}.", plan=TimerPlan(seconds=secs, label=raw))

    # Fuzzy-normalize command if slightly garbled
    if not any(k in low for k in ("volume", "brightness", "lock", "window", "scroll", "battery", "wifi", "wi-fi", "bluetooth")):
        match = process.extractOne(low, _CONTROL_KEYWORDS, scorer=fuzz.WRatio)
        if match and match[1] >= 78:
            low = match[0]

    # Volume
    if "volume" in low or "mute" in low or "unmute" in low:
        if "unmute" in low or "mute" in low:
            _tap_vk(0xAD)  # VK_VOLUME_MUTE
            return ActionResult.success("Toggled mute.")
        if "up" in low or "increase" in low or "raise" in low:
            _tap_vk(0xAF, times=4)  # VK_VOLUME_UP
            return ActionResult.success("Volume turned up.")
        if "down" in low or "decrease" in low or "lower" in low:
            _tap_vk(0xAE, times=4)  # VK_VOLUME_DOWN
            return ActionResult.success("Volume turned down.")
        pct = _parse_number(low)
        if pct is not None:
            _run_ps(
                "$w = New-Object -ComObject WScript.Shell; "
                "1..50 | ForEach-Object { $w.SendKeys([char]174) }; "
                f"1..{max(0, min(50, pct // 2))} | ForEach-Object {{ $w.SendKeys([char]175) }}"
            )
            return ActionResult.success(f"Volume set to around {pct}%.")

    # Brightness
    if "brightness" in low:
        pct = _parse_number(low)
        if pct is None:
            pct = 75 if "up" in low or "increase" in low else 35
        code, _ = _run_ps(f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, {pct})")
        return ActionResult.success(f"Brightness set to {pct}%.") if code == 0 else ActionResult.failure("Brightness control unavailable on this display.")

    # Lock screen
    if re.search(r"\block\b", low):
        if sys.platform == "win32":
            ctypes.windll.user32.LockWorkStation()
        return ActionResult.success("Screen locked.")

    # Window management
    if "switch window" in low or "alt tab" in low:
        _send_hotkey(0x12, 0x09)  # Alt+Tab
        return ActionResult.success("Switched window.")
    if "snap" in low and "left" in low:
        _send_hotkey(0x5B, 0x25)  # Win+Left
        return ActionResult.success("Snapped window left.")
    if "snap" in low and "right" in low:
        _send_hotkey(0x5B, 0x27)  # Win+Right
        return ActionResult.success("Snapped window right.")
    if "minimize" in low and sys.platform == "win32":
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return ActionResult.failure("No active window to minimize.")
        ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        return ActionResult.success("Window minimized.")
    if "maximize" in low and sys.platform == "win32":
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return ActionResult.failure("No active window to maximize.")
        ctypes.windll.user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
        return ActionResult.success("Window maximized.")
    if "close window" in low and sys.platform == "win32":
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return ActionResult.failure("No active window to close.")
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return ActionResult.success("Closed active window.")

    # Scroll
    if "scroll" in low:
        delta = 420 if "up" in low else -420
        if sys.platform == "win32":
            ctypes.windll.user32.mouse_event(0x0800, 0, 0, delta, 0)  # MOUSEEVENTF_WHEEL
        return ActionResult.success("Scrolled up." if delta > 0 else "Scrolled down.")

    # Battery
    if "battery" in low:
        try:
            import psutil

            bat = psutil.sensors_battery()
            if bat is None:
                return ActionResult.success("No battery detected (desktop/AC).")
            plug = "plugged in" if bat.power_plugged else "on battery"
            return ActionResult.success(f"Battery is at {bat.percent:.0f}% ({plug}).")
        except Exception as exc:
            return ActionResult.failure(f"Could not read battery: {exc}")

    # Wi-Fi / Bluetooth
    if "wifi" in low or "wi-fi" in low:
        state = "enabled" if ("on" in low or "enable" in low) else "disabled"
        iface_name = "Wi-Fi"
        rc_i, out_i = _run_ps("(netsh wlan show interfaces | Select-String '^\\s*Name\\s*:').Line -replace '^\\s*Name\\s*:\\s*', '' | Select-Object -First 1")
        if rc_i == 0 and out_i.strip():
            iface_name = out_i.strip().splitlines()[0].strip()
        safe_iface = iface_name.replace("'", "''")
        code, _ = _run_ps(f"netsh interface set interface '{safe_iface}' admin={state}")
        return ActionResult.success(f"Wi-Fi {state}.") if code == 0 else ActionResult.failure("Wi-Fi toggle requires Administrator rights.")

    if "bluetooth" in low:
        turn_on = "on" in low or "enable" in low
        code, _ = _run_ps(
            f"Get-PnpDevice -Class Bluetooth | {'Enable-PnpDevice' if turn_on else 'Disable-PnpDevice'} -Confirm:$false -ErrorAction SilentlyContinue"
        )
        return ActionResult.success(f"Bluetooth {'enabled' if turn_on else 'disabled'}.") if code == 0 else ActionResult.failure("Bluetooth toggle requires Administrator rights.")

    return ActionResult.failure(f"Unrecognized system control command: {raw}")
