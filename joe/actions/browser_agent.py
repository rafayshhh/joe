"""One visible, reusable Playwright session on its owning thread."""

from __future__ import annotations

import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from joe.actions.base import ActionContext, ActionResult

log = logging.getLogger(__name__)

_URL_RE = re.compile(
    r"https?://[^\s<>\"']+|(?:[a-z][a-z0-9-]*\.)+[a-z]{2,}(?:/[^\s<>\"']*)?",
    re.IGNORECASE,
)


class BrowserSession:
    def __init__(self):
        self.owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="joe-browser")
        self.busy = threading.Lock()
        self.driver = self.browser = self.page = None

    def open(self, instruction):
        if not self.busy.acquire(blocking=False):
            return ActionResult.failure(
                "Browser is busy. Try again when the current action finishes."
            )
        try:
            job = self.owner.submit(self._execute, instruction)
        except RuntimeError:
            self.busy.release()
            return ActionResult.failure("Browser is shutting down.")
        job.add_done_callback(lambda _: self.busy.release())
        try:
            return job.result(timeout=45)
        except TimeoutError:
            return ActionResult.failure(
                "Browser action timed out. Check the window before retrying."
            )

    def _execute(self, instruction):
        try:
            if self.driver is None:
                from playwright.sync_api import sync_playwright

                self.driver = sync_playwright().start()
            if self.browser is None or not self.browser.is_connected():
                self.browser = self.driver.chromium.launch(
                    headless=False, timeout=15000
                )
                self.page = None
            if self.page is None or self.page.is_closed():
                self.page = self.browser.new_page()
                self.page.set_default_timeout(6000)
            page = self.page
            match = _URL_RE.search(instruction)
            url = (
                match.group(0).rstrip(".,;:!?)") if match else "https://www.google.com"
            )
            if not url.lower().startswith(("http://", "https://")):
                url = f"https://{url}"
            page.bring_to_front()
            response = page.goto(url, wait_until="domcontentloaded", timeout=15000)
            if response and response.status >= 400:
                return ActionResult.failure(f"Page returned HTTP {response.status}.")
            search = re.search(
                r"\b(?:search for|search|type)\s+(.+)", instruction, re.IGNORECASE
            )
            if search:
                box = page.locator(
                    "input[type=search]:visible, input[name=q]:visible, textarea[name=q]:visible, input[type=text]:visible"
                ).first
                if not box.count():
                    return ActionResult.failure(
                        "Page opened, but no search field was found."
                    )
                box.fill(search.group(1))
                box.press("Enter")
                page.wait_for_load_state("domcontentloaded", timeout=8000)
            if "scroll" in instruction.lower():
                page.mouse.wheel(0, 600)
            return ActionResult.success(
                "Search submitted." if search else "Browser page opened."
            )
        except Exception as exc:
            log.warning("Browser automation failed (%s)", type(exc).__name__)
            return ActionResult.failure(
                "Browser automation failed. Check Chromium installation and the page."
            )

    def _close(self):
        try:
            if self.browser and self.browser.is_connected():
                self.browser.close()
        finally:
            if self.driver:
                self.driver.stop()

    def shutdown(self):
        try:
            self.owner.submit(self._close).result(timeout=3)
        except Exception as exc:
            log.warning("Browser shutdown incomplete (%s)", type(exc).__name__)
        finally:
            self.owner.shutdown(wait=False)


SESSION = BrowserSession()


def run(argument: str, _ctx: ActionContext) -> ActionResult:
    instruction = (argument or "").strip()
    if not instruction:
        return ActionResult.failure("What should I do in the browser?")
    return SESSION.open(instruction)
