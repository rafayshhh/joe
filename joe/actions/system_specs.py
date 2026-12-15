"""Deep PC hardware specs, SMART storage health, and temperature diagnostics."""

from __future__ import annotations

import ctypes
import json
import logging
import platform
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from joe.actions.base import ActionContext, ActionResult

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


@dataclass(frozen=True)
class HardwareDialogPlan:
    """UI plan instructing app.py to open a hardware diagnostic dialog."""

    kind: str  # "storage" | "temperatures" | "system"
    title: str
    summary: str
    payload: dict = field(default_factory=dict)
    admin_note: str = ""


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run_ps(script: str, timeout: float = 6.0) -> str:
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


def _gpu_info() -> str:
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu,memory.used,memory.total", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=_NO_WINDOW,
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 4:
                return f"{parts[0]} ({parts[1]}°C, VRAM {parts[2]}/{parts[3]})"
    except (OSError, subprocess.SubprocessError):
        pass
    out = _run_ps("(Get-CimInstance Win32_VideoController | Select-Object -First 1 -ExpandProperty Name)")
    return out or "Integrated/Unknown GPU"


def _gpu_temp() -> str:
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=_NO_WINDOW,
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 2:
                return f"{parts[1]}°C ({parts[0]})"
    except (OSError, subprocess.SubprocessError):
        pass
    return "N/A (no NVIDIA sensor exposed)"


def _cpu_temp() -> str:
    try:
        import psutil

        if hasattr(psutil, "sensors_temperatures"):
            temps = psutil.sensors_temperatures() or {}
            for entries in temps.values():
                if entries:
                    return f"{entries[0].current:.1f}°C"
    except Exception as exc:
        log.debug("psutil temperature read skipped: %s", exc)
    out = _run_ps(
        "$t = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature "
        "-ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty CurrentTemperature; "
        "if ($t) { [math]::Round(($t / 10) - 273.15, 1) }"
    )
    return f"{out}°C" if out else "N/A (requires admin or sensor driver)"


def _storage_health_and_temps() -> list[str]:
    script = (
        "Get-PhysicalDisk | ForEach-Object { "
        "$rel = $_ | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue; "
        "$t = if ($rel -and $rel.Temperature) { \"$($rel.Temperature)C\" } else { 'N/A' }; "
        "$w = if ($rel -and $rel.Wear) { \"wear $($rel.Wear)%\" } else { '' }; "
        "\"$($_.FriendlyName) [$($_.MediaType), $($_.HealthStatus), temp=$t $w]\" "
        "}"
    )
    out = _run_ps(script, timeout=6.0)
    return [line.strip() for line in out.splitlines() if line.strip()]


def collect_storage_health() -> dict:
    """Collect structured storage device health, SMART counters, and volumes."""
    devices: list[dict] = []
    volumes: list[dict] = []
    missing_smart = False

    ps_disks = (
        "Get-PhysicalDisk | ForEach-Object { "
        "$rel = $_ | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue; "
        "[PSCustomObject]@{ "
        "Model = $_.FriendlyName; "
        "MediaType = [string]$_.MediaType; "
        "BusType = [string]$_.BusType; "
        "SizeBytes = [int64]$_.Size; "
        "Health = [string]$_.HealthStatus; "
        "Wear = if ($rel -and $null -ne $rel.Wear) { [int]$rel.Wear } else { $null }; "
        "PowerOnHours = if ($rel -and $null -ne $rel.PowerOnHours) { [int]$rel.PowerOnHours } else { $null }; "
        "TempC = if ($rel -and $null -ne $rel.Temperature) { [int]$rel.Temperature } else { $null }; "
        "ReadErrors = if ($rel -and $null -ne $rel.ReadErrorsTotal) { [int64]$rel.ReadErrorsTotal } else { 0 }; "
        "WriteErrors = if ($rel -and $null -ne $rel.WriteErrorsTotal) { [int64]$rel.WriteErrorsTotal } else { 0 } "
        "} } | ConvertTo-Json -Compress"
    )
    raw = _run_ps(ps_disks, timeout=8.0)
    if raw:
        try:
            parsed = json.loads(raw)
            rows = parsed if isinstance(parsed, list) else [parsed]
            for r in rows:
                if not isinstance(r, dict):
                    continue
                bus = str(r.get("BusType") or "")
                media = str(r.get("MediaType") or "")
                kind = "NVMe" if bus.upper() == "NVME" else ("USB" if bus.upper() == "USB" else (media or "Disk"))
                health = str(r.get("Health") or "Unknown")
                wear = r.get("Wear")
                temp = r.get("TempC")
                poh = r.get("PowerOnHours")
                if wear is None and temp is None:
                    missing_smart = True
                warnings: list[str] = []
                if health.lower() not in {"healthy", "ok"}:
                    warnings.append(f"Health={health}")
                if isinstance(wear, int) and wear >= 80:
                    warnings.append(f"High wear {wear}%")
                if isinstance(temp, int) and temp >= 65:
                    warnings.append(f"High temp {temp}°C")
                if int(r.get("ReadErrors") or 0) > 0 or int(r.get("WriteErrors") or 0) > 0:
                    warnings.append("I/O errors logged")

                status = "green"
                if health.lower() in {"unhealthy", "failed"} or (isinstance(wear, int) and wear >= 90):
                    status = "red"
                elif warnings or health.lower() != "healthy":
                    status = "amber"

                size_gb = round(int(r.get("SizeBytes") or 0) / (1024**3), 1)
                devices.append({
                    "model": str(r.get("Model") or "Unknown Drive"),
                    "type": kind,
                    "size_gb": size_gb,
                    "health": health,
                    "wear": f"{wear}%" if wear is not None else "N/A",
                    "power_on_hours": f"{poh:,}h" if poh is not None else "N/A",
                    "temp": f"{temp}°C" if temp is not None else "N/A",
                    "warnings": ", ".join(warnings) if warnings else "None",
                    "status": status,
                })
        except (ValueError, TypeError) as exc:
            log.debug("Storage JSON parse skipped: %s", exc)

    try:
        import psutil

        for part in psutil.disk_partitions(all=False):
            try:
                u = shutil.disk_usage(part.mountpoint)
                volumes.append({
                    "mount": part.mountpoint,
                    "fstype": part.fstype,
                    "used_gb": round(u.used / (1024**3), 1),
                    "free_gb": round(u.free / (1024**3), 1),
                    "total_gb": round(u.total / (1024**3), 1),
                })
            except OSError:
                continue
    except ImportError:
        pass

    admin_note = ""
    if missing_smart and not is_admin():
        admin_note = "Some SMART wear/temperature/power-on-hour counters require Administrator elevation."
    elif not devices:
        admin_note = "Physical disk SMART query unavailable without Administrator rights; showing volume usage."

    return {"devices": devices, "volumes": volumes, "admin_note": admin_note}


def collect_temperatures() -> dict:
    """Collect CPU, GPU, and per-drive temperatures."""
    cpu = _cpu_temp()
    gpu = _gpu_temp()
    drives: list[dict] = []
    storage = collect_storage_health()
    for d in storage.get("devices", []):
        drives.append({"model": d["model"], "temp": d["temp"], "status": d["status"]})

    admin_note = ""
    if (
        ("requires admin" in cpu.lower() or (drives and all(d["temp"] == "N/A" for d in drives)))
        and not is_admin()
    ):
        admin_note = "Some thermal sensors (WMI/SMART) require Administrator rights or vendor drivers."
    return {"cpu": cpu, "gpu": gpu, "drives": drives, "admin_note": admin_note}


def collect_system_properties() -> dict:
    """Collect OS, CPU, RAM, GPU, motherboard, BIOS, uptime, and network adapters."""
    os_str = f"{platform.system()} {platform.release()} ({platform.version()})"
    cpu_name = _run_ps("(Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name)") or platform.processor()
    board = _run_ps("$b = Get-CimInstance Win32_BaseBoard | Select-Object -First 1; \"$($b.Manufacturer) $($b.Product)\"") or "Unknown"
    bios = _run_ps("$b = Get-CimInstance Win32_BIOS | Select-Object -First 1; \"$($b.SMBIOSBIOSVersion) ($($b.ReleaseDate))\"") or "Unknown"

    ram_str = "Unknown"
    uptime_str = "Unknown"
    adapters: list[dict] = []
    try:
        import psutil

        mem = psutil.virtual_memory()
        ram_str = f"{mem.used / (1024**3):.1f} / {mem.total / (1024**3):.1f} GB ({mem.percent}%)"
        up_sec = max(0, int(time.time() - psutil.boot_time()))
        uptime_str = str(timedelta(seconds=up_sec))
        for name, addrs in psutil.net_if_addrs().items():
            ips = [a.address for a in addrs if a.family == socket.AF_INET and not a.address.startswith("127.")]
            if ips:
                adapters.append({"name": name, "ip": ", ".join(ips)})
    except ImportError:
        pass

    return {
        "os": os_str,
        "cpu": cpu_name,
        "ram": ram_str,
        "gpu": _gpu_info(),
        "motherboard": board,
        "bios": bios,
        "uptime": uptime_str,
        "adapters": adapters,
        "hostname": socket.gethostname(),
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def run_storage_health(_argument: str, _ctx: ActionContext) -> ActionResult:
    data = collect_storage_health()
    devices = data.get("devices", [])
    if devices:
        bad = [d for d in devices if d["status"] != "green"]
        if bad:
            summary = f"{len(devices)} drives checked — {len(bad)} need attention ({bad[0]['model']}: {bad[0]['health']})."
        else:
            summary = f"All {len(devices)} drives look healthy."
    else:
        vols = data.get("volumes", [])
        summary = f"Checked {len(vols)} storage volume(s); SMART details need elevation."
    plan = HardwareDialogPlan(
        kind="storage",
        title="STORAGE HEALTH // SMART DIAGNOSTICS",
        summary=summary,
        payload=data,
        admin_note=data.get("admin_note", ""),
    )
    return ActionResult.success(summary, plan=plan)


def run_temperatures(_argument: str, _ctx: ActionContext) -> ActionResult:
    data = collect_temperatures()
    summary = f"CPU is at {data['cpu']} and GPU is at {data['gpu']}."
    plan = HardwareDialogPlan(
        kind="temperatures",
        title="THERMAL TELEMETRY // TEMPERATURES",
        summary=summary,
        payload=data,
        admin_note=data.get("admin_note", ""),
    )
    return ActionResult.success(summary, plan=plan)


def run(argument: str, ctx: ActionContext) -> ActionResult:
    low = (argument or "").lower()
    if any(w in low for w in ("storage", "disk", "ssd", "nvme")):
        return run_storage_health(argument, ctx)
    if any(w in low for w in ("temp", "thermal")):
        return run_temperatures(argument, ctx)

    data = collect_system_properties()
    summary = f"OS: {platform.system()} {platform.release()}, CPU: {data['cpu']}, RAM: {data['ram']}."
    plan = HardwareDialogPlan(
        kind="system",
        title="SYSTEM PROPERTIES // HARDWARE SPECS",
        summary=summary,
        payload=data,
    )
    return ActionResult.success(summary, plan=plan)
