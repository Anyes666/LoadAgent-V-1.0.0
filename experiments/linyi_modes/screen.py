"""Use the installed Chrome in offline mode on the exact single-file HTML."""
import sys
from playwright.sync_api import sync_playwright
from experiments.linyi_automation import browser_check as runtime
from .archive import Run,UI,read,dump,check,ROOT
from .web import DEPS,NAME

def run(site):
    with Run("preview",f"screen {site}",[*DEPS,"screen.py",*UI.glob("*.*"),ROOT/"experiments/linyi_automation/browser_check.py"],site=site) as r:
        file=r.get(site,"交付/"+NAME,"site")
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=runtime.CHROME,headless=True)
            page=browser.new_page(viewport={"width":1440,"height":970},offline=True)
            errors=[]
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(file.as_uri())
            page.wait_for_selector('.metrics')
            page.screenshot(path=r.private/"overview.png",full_page=True)
            page.get_by_text("班次回放",exact=True).click()
            page.wait_for_selector(".phases")
            page.screenshot(path=r.private/"flow.png",full_page=True)
            page.get_by_text("价格试算",exact=True).click()
            page.wait_for_selector(".pricing")
            page.screenshot(path=r.private/"price.png",full_page=True)
            page.set_viewport_size(dict(width=390,height=844))
            page.get_by_text("经营对照",exact=True).click()
            page.screenshot(path=r.private/"phone.png",full_page=True)
            browser.close()
            check(not errors,"script error")
            dump(r.out/"preview.json",dict(site=site,errors=0))
if __name__=="__main__":
    run(sys.argv[1])
