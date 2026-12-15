"""Open a website or URL in the default browser upon user request."""

from __future__ import annotations

import logging
import webbrowser

from joe.actions.base import ActionContext, ActionResult

log = logging.getLogger(__name__)

_SHORTCUTS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "reddit": "https://www.reddit.com",
    "gmail": "https://mail.google.com",
    "chatgpt": "https://chatgpt.com",
    "spotify": "https://open.spotify.com",
}


def run(argument: str, _ctx: ActionContext) -> ActionResult:
    raw = (argument or "").strip()
    if not raw:
        return ActionResult.failure("Open which website?")

    lowered = raw.lower()
    if lowered in _SHORTCUTS:
        url = _SHORTCUTS[lowered]
    elif lowered.startswith(("http://", "https://")):
        url = raw
    elif "." in raw and " " not in raw:
        url = f"https://{raw}"
    else:
        url = f"https://www.{lowered.replace(' ', '')}.com"

    log.info("Opening browser URL: %s", url)
    webbrowser.open(url)
    return ActionResult.success(f"Opening {url}")
