"""Offline rendering with a local browser, no production services."""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright
from experiments.linyi_automation import browser_check as runtime
from .archive import Run, UI, HERE, ROOT, digest, check, dump
from .web import DEPS, NAME

PREVIEW=DEPS+[ROOT/"experiments/linyi_automation/browser_check.py","preview.py",*UI.glob("*.*")]


def preview(site):
    with Run("preview","preview "+site,PREVIEW,site=site) as r:
        path=r.get(site,"交付/"+NAME,"site")
        faults=[]
        with sync_playwright() as engine:
            browser=engine.chromium.launch(executable_path=runtime.CHROME,headless=True)
            page=browser.new_page(offline=True,viewport={"width":1440,"height":1000})
            page.on("pageerror",lambda e:faults.append(str(e)))
            page.set_default_timeout(12000)
            page.goto(path.as_uri())
            page.wait_for_selector("nav")
            layout={}
            for w in (1440,390):
                page.set_viewport_size(dict(width=w,height=1000))
                for n in range(5):
                    page.locator("nav button").nth(n).click()
                    if n==4:
                        page.wait_for_selector(".tickets")
                    layout[f"screen-{w}-{n}"]=page.evaluate("document.documentElement.scrollWidth")
                    page.screenshot(path=r.private/f"screen-{w}-{n}.png",full_page=True)
            browser.close()
        dump(r.out/"render.json",dict(faults=len(faults),widths=layout,file=digest(path)))
        check(not faults,"browser fault")

if __name__=="__main__":
    preview(sys.argv[1])
