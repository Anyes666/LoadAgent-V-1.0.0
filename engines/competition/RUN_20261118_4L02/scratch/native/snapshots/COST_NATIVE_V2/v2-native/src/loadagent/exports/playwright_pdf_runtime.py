"""Thread-local Playwright browsers for PDF rendering on Windows."""

from __future__ import annotations

import threading
from typing import Any, Sequence


_THREAD_RESOURCES = threading.local()


def reusable_chromium(*, args: Sequence[str] = ()) -> Any:
    """Return one browser per thread and launch-argument set.

    Closing Chromium can block after a successful PDF write on the supported
    Windows runtime. Pages are still closed by each caller; browser processes
    are reused until their owning Python process exits.
    """
    key = tuple(str(value) for value in args)
    resources = getattr(_THREAD_RESOURCES, "resources", None)
    if resources is None:
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:  # pragma: no cover - environment specific
            raise RuntimeError("playwright_unavailable") from exc
        resources = {
            "playwright": sync_playwright().start(),
            "browsers": {},
        }
        _THREAD_RESOURCES.resources = resources
    current = resources["browsers"].get(key)
    if current is not None:
        browser = current
        if browser.is_connected():
            return browser

    playwright = resources["playwright"]
    browser = playwright.chromium.launch(headless=True, args=list(key))
    resources["browsers"][key] = browser
    return browser


def close_reusable_chromium() -> None:
    """Close this thread's reusable browsers and Playwright manager."""
    resources = getattr(_THREAD_RESOURCES, "resources", None)
    if resources is None:
        return
    try:
        for browser in tuple(resources.get("browsers", {}).values()):
            try:
                browser.close()
            except Exception:
                pass
        resources.get("browsers", {}).clear()
    finally:
        playwright = resources.get("playwright")
        try:
            if playwright is not None:
                playwright.stop()
        except Exception:
            pass
        try:
            del _THREAD_RESOURCES.resources
        except AttributeError:
            pass


__all__ = ["close_reusable_chromium", "reusable_chromium"]
