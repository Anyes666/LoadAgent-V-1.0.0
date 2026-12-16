"""Headless offline inspection of the exact single-file artifact."""
from playwright.sync_api import sync_playwright
from experiments.linyi_automation import browser_check as runtime
from .archive import Run,ROOT,UI,digest,dump,check,read
from .web import NAME,FILES,feed
from .cohorts import source_seal

SITE="RUN_20261216_030807_site"
SITE_PIN="ce7bfa00ffba404004de62f4be48e887b9c13b63d7b74bdf04580e1b23dd0b2a"
SOURCES=[*FILES,ROOT/"experiments/linyi_automation/browser_check.py","preview.py",*UI.glob("*.*")]


def identity(r,tag=SITE,pin=SITE_PIN):
    r.seal(tag,pin)
    x=read(r.get(tag,"build.json","site"))
    p=r.get(tag,"交付/"+NAME)
    check(digest(p)==x["sha256"] and x["payload"]==digest(feed(r)),"bundle receipt")
    return p


def snapshots(page,folder,widths):
    panels={}
    for w in widths:
        page.set_viewport_size({"width":w,"height":985})
        for k in range(4):
            page.locator(f"button[data-tab='{k}']").click()
            page.evaluate("window.scrollTo(0,0)")
            dims=page.evaluate("""() => [document.documentElement.scrollWidth,
             ...Array.from(document.querySelectorAll('h1,nav,nav button,.balance,.facts div,.picks,select,.track,.tag'))
             .filter(x=>x.clientWidth&&x.scrollWidth>x.clientWidth+2).map(q=>q.className||q.tagName)]""")
            name=f"screen_{w}_{k}"
            panels[name]=dims
            page.screenshot(path=folder/(name+".png"))
    return panels


def run():
    with Run("preview","preview",SOURCES,offline=True,stageName="visual") as r:
        p=identity(r)
        with sync_playwright() as client:
            browser=client.chromium.launch(executable_path=runtime.CHROME,headless=True)
            errors=[]
            page=browser.new_page(offline=True,device_scale_factor=.8)
            page.on("pageerror",lambda err:errors.append(str(err)))
            page.goto(p.as_uri())
            page.wait_for_selector("nav button",timeout=9000)
            viz=snapshots(page,r.private,[1366,390])
            r.note(str(viz))
            dump(r.out/"preview.json",dict(dimensions=viz,errors=errors))
            browser.close()
            check(not errors,"render error")


if __name__=="__main__":
    run()
