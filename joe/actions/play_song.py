"""Find a video on YouTube with yt-dlp and open it in the default browser.

Nothing is downloaded. If yt-dlp does not answer within 8 seconds, the YouTube
search page for the same query is opened instead.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import webbrowser
from urllib.parse import quote_plus

from joe.actions.base import ActionContext, ActionResult

log = logging.getLogger(__name__)

WATCH_URL = "https://www.youtube.com/watch?v={video_id}"
SEARCH_URL = "https://www.youtube.com/results?search_query={query}"
SEARCH_TIMEOUT_S = 8
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _search_frozen(search: str) -> str | None:
    outcome: dict = {}

    def work() -> None:
        import yt_dlp

        try:
            opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "extract_flat": True}
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(search, download=False)
            entries = (info or {}).get("entries") or []
            if entries and entries[0].get("id"):
                outcome["id"] = str(entries[0]["id"]).strip()
        except (yt_dlp.utils.DownloadError, OSError, RuntimeError) as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=work, name="joe-ytdlp", daemon=True)
    worker.start()
    worker.join(SEARCH_TIMEOUT_S)
    if worker.is_alive():
        log.warning("yt-dlp timed out after %s seconds", SEARCH_TIMEOUT_S)
        return None
    if "error" in outcome:
        log.error("yt-dlp failed: %s", outcome["error"])
        return None
    video_id = outcome.get("id")
    if not video_id:
        return None
    url = WATCH_URL.format(video_id=video_id)
    log.info("yt-dlp url: %s", url)
    return url


def search_watch_url(query: str) -> str | None:
    """Return the watch URL of the first yt-dlp hit, or None."""
    search = f"ytsearch1:{query}"
    log.info("yt-dlp search query: %s", search)
    if getattr(sys, "frozen", False):
        return _search_frozen(search)

    command = [
        sys.executable,
        "-m",
        "yt_dlp",
        search,
        "--get-id",
        "--no-download",
        "--no-warnings",
        "--no-playlist",
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=SEARCH_TIMEOUT_S,
            check=False,
            creationflags=_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        log.exception("yt-dlp timed out after %s seconds", SEARCH_TIMEOUT_S)
        return None
    except OSError:
        log.exception("yt-dlp could not be started")
        return None

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        log.error("yt-dlp failed (exit %s): %s", completed.returncode, detail[:500])
        return None

    lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
    if not lines:
        log.info("yt-dlp url: (none)")
        return None
    url = WATCH_URL.format(video_id=lines[0])
    log.info("yt-dlp url: %s", url)
    return url


def open_in_browser(url: str) -> None:
    log.info("opening url: %s", url)
    webbrowser.open(url)


def run(argument: str, ctx: ActionContext) -> ActionResult:
    query = " ".join((argument or "").split())
    if not query:
        return ActionResult.failure("Play what?")

    url = search_watch_url(query)
    if url:
        open_in_browser(url)
        return ActionResult.success(f"Playing {query}")

    search_url = SEARCH_URL.format(query=quote_plus(query))
    log.info("yt-dlp returned nothing, opening YouTube search")
    open_in_browser(search_url)
    return ActionResult.success(f"Opened YouTube search for {query}")


def update_yt_dlp() -> str:
    """Run pip install -U yt-dlp with this project's interpreter."""
    if getattr(sys, "frozen", False):
        return "yt-dlp updates require running from Python"
    command = [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"]
    log.info("Updating yt-dlp: %s", " ".join(command))
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            creationflags=_NO_WINDOW,
        )
    except Exception:
        log.exception("Could not update yt-dlp")
        return "yt-dlp update failed, see logs/joe.log"
    tail = (completed.stdout or "") + (completed.stderr or "")
    log.info("yt-dlp update finished with exit %s", completed.returncode)
    if completed.returncode != 0:
        log.error("yt-dlp update output: %s", tail[-500:])
        return "yt-dlp update failed, see logs/joe.log"
    return "yt-dlp is up to date"
