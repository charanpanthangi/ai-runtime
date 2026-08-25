"""MCP server exposing Playwright browser automation ("computer use").

Playwright's sync API refuses to run inside an active asyncio event loop --
but every MCP tool call in this harness is dispatched from act(), which runs
inside one (see src/harness/nodes.py). So every actual Playwright call here
runs on a single persistent worker thread (no asyncio loop of its own) via
a ThreadPoolExecutor, blocked on synchronously; each @mcp.tool() function
itself stays an ordinary sync function, consistent with every other MCP
server and with how MCPToolClient.call() invokes them.

Browser/page state is module-level and lazy: nothing launches until the
first open_browser() call, and later calls reuse the same browser/page so a
multi-step flow (open -> fill -> submit -> screenshot) shares one session.

Run standalone: python src/mcp_servers/browser_server.py
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("browser")

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="playwright")
_state: dict = {"playwright": None, "browser": None, "page": None}


def _run_on_worker[T](fn: Callable[[], T]) -> T:
    """Run fn() on the single persistent Playwright worker thread and block
    for its result -- safe to call from within act()'s asyncio event loop
    because the actual sync Playwright calls never touch that loop's thread."""
    return _executor.submit(fn).result()


def _require_page():
    page = _state["page"]
    if page is None:
        raise RuntimeError("No open page -- call open_browser(url) first.")
    return page


def _open_browser_job(url: str) -> dict:
    from playwright.sync_api import sync_playwright

    if _state["playwright"] is None:
        _state["playwright"] = sync_playwright().start()
    if _state["browser"] is None:
        _state["browser"] = _state["playwright"].chromium.launch(headless=True)
    if _state["page"] is None:
        _state["page"] = _state["browser"].new_page()

    page = _state["page"]
    page.goto(url)
    return {"success": True, "title": page.title(), "url": page.url}


def _click_element_job(selector: str) -> dict:
    _require_page().click(selector)
    return {"success": True, "selector": selector}


def _fill_form_job(selector: str, value: str) -> dict:
    _require_page().fill(selector, value)
    return {"success": True, "selector": selector, "value": value}


def _submit_login_job(username: str, password: str) -> dict:
    page = _require_page()
    page.fill("#username", username)
    page.fill("#password", password)
    with page.expect_response(lambda r: r.url.endswith("/login")) as response_info:
        page.click("#submit")
    response = response_info.value
    return {"success": True, "status_code": response.status, "response_text": response.text()}


def _get_page_text_job() -> str:
    return _require_page().inner_text("body")


def _take_screenshot_job(path: str) -> dict:
    target = Path(path)
    if not target.is_absolute():
        target = _PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    _require_page().screenshot(path=str(target))
    return {"success": True, "path": str(target)}


def _close_browser_job() -> dict:
    if _state["browser"] is not None:
        _state["browser"].close()
    if _state["playwright"] is not None:
        _state["playwright"].stop()
    _state["playwright"] = None
    _state["browser"] = None
    _state["page"] = None
    return {"success": True}


@mcp.tool()
def open_browser(url: str) -> dict:
    """Launch a headless Chromium browser (if not already running) and navigate to url."""
    return _run_on_worker(lambda: _open_browser_job(url))


@mcp.tool()
def click_element(selector: str) -> dict:
    """Click a CSS selector on the current page."""
    return _run_on_worker(lambda: _click_element_job(selector))


@mcp.tool()
def fill_form(selector: str, value: str) -> dict:
    """Fill a form field identified by a CSS selector."""
    return _run_on_worker(lambda: _fill_form_job(selector, value))


@mcp.tool()
def submit_login(username: str, password: str) -> dict:
    """Fill and submit the login form (#username, #password, #submit) on the current page."""
    return _run_on_worker(lambda: _submit_login_job(username, password))


@mcp.tool()
def get_page_text() -> str:
    """Return the visible text content of the current page."""
    return _run_on_worker(_get_page_text_job)


@mcp.tool()
def take_screenshot(path: str = "data/screenshots/latest.png") -> dict:
    """Save a screenshot of the current page to path (relative to the project root)."""
    return _run_on_worker(lambda: _take_screenshot_job(path))


@mcp.tool()
def close_browser() -> dict:
    """Close the browser and release Playwright resources."""
    return _run_on_worker(_close_browser_job)


if __name__ == "__main__":
    mcp.run()
