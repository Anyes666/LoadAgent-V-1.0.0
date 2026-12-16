"""Render the hand-authored process diagram from its SVG source with the local Windows font set."""
from pathlib import Path
from playwright.sync_api import sync_playwright

FIG = Path(__file__).resolve().parents[2]/"docs/research/临沂货物适配_LY-CARGO-FIT-1.2/figures/flow.svg"


def render():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",headless=True)
        try:
            ctx = browser.new_context(offline=True, viewport={"width":1800,"height":940}, device_scale_factor=1)
            page = ctx.new_page()
            page.goto(FIG.as_uri(),wait_until="load")
            page.evaluate("document.fonts.ready")
            if not page.locator("svg").evaluate("e=>e.width.baseVal.value==1800 && e.height.baseVal.value==940"):
                raise ValueError("flow viewport")
            page.screenshot(path=FIG.with_suffix(".png"))
        finally:
            browser.close()


if __name__ == "__main__":
    render()
