"""Windows media control & now-playing awareness via GSMTC WinRT."""

from __future__ import annotations

import logging
import subprocess
import sys

from joe.actions.base import ActionContext, ActionResult

log = logging.getLogger(__name__)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

_VALID_CMDS = {"status", "now_playing", "play", "pause", "toggle", "next", "previous"}


def normalize_media_command(argument: str) -> str:
    low = (argument or "").strip().lower()
    if any(w in low for w in ("next", "skip")):
        return "next"
    if any(w in low for w in ("prev", "previous", "back")):
        return "previous"
    if "pause" in low:
        return "pause"
    if "resume" in low or low == "play":
        return "play"
    if any(w in low for w in ("what", "playing", "song", "track", "status")):
        return "status"
    return "toggle"


def run(argument: str, _ctx: ActionContext) -> ActionResult:
    if sys.platform != "win32":
        return ActionResult.failure("Windows media control is only available on Windows.")

    cmd = normalize_media_command(argument)
    if cmd not in _VALID_CMDS:
        cmd = "status"

    ps = (
        "$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, "
        "Windows.Media.Control, ContentType=WindowsRuntime]; "
        "$mgr = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]"
        "::RequestAsync().GetAwaiter().GetResult(); "
        "$s = $mgr.GetCurrentSession(); "
        "if (-not $s) { Write-Output 'NO_SESSION'; exit 0 }; "
    )
    if cmd == "status":
        ps += (
            "$p = $s.TryGetMediaPropertiesAsync().GetAwaiter().GetResult(); "
            "Write-Output ($p.Title + ' — ' + $p.Artist)"
        )
    else:
        method = {
            "play": "TryPlayAsync",
            "pause": "TryPauseAsync",
            "toggle": "TryTogglePlayPauseAsync",
            "next": "TrySkipNextAsync",
            "previous": "TrySkipPreviousAsync",
        }[cmd]
        ps += f"$null = $s.{method}().GetAwaiter().GetResult(); Write-Output 'OK'"

    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("GSMTC media command failed: %s", exc)
        return ActionResult.failure("Could not query Windows media session.")

    if res.returncode != 0:
        log.warning("GSMTC media command exited %s: %s", res.returncode, (res.stderr or "").strip())
        return ActionResult.failure("Could not query Windows media session.")

    out = (res.stdout or "").strip()
    if out == "NO_SESSION" or not out:
        return ActionResult.failure("Nothing is playing right now.")
    if cmd == "status":
        return ActionResult.success(f"Now playing: {out}")
    return ActionResult.success(f"Media: {cmd}.")
