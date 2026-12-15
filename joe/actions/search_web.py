"""Open a web search for the query in the default browser."""

from __future__ import annotations

import logging
import webbrowser
from urllib.parse import quote_plus

from joe.actions.base import ActionContext, ActionResult

log = logging.getLogger(__name__)


def run(argument: str, ctx: ActionContext) -> ActionResult:
    query = (argument or "").strip()
    if not query:
        return ActionResult.failure("Search for what?")

    url = ctx.config.search.engine_url.format(query=quote_plus(query))
    log.info("Opening search %s", url)
    webbrowser.open(url)
    return ActionResult.success(f"Searching for {query}")
