"""Inspect the local, offline, single-file artifact. No app server, no external access."""
from pathlib import Path
from playwright.sync_api import sync_playwright
from .archive import Run,check,dump,digest,read
from .web import feed,FILES,NAME

UI_BUILD="RUN_20261216_102421_site"
B_SHA="04813d49875c92ec3da5eb0707c7bb46be5840f21edbc08face4339246b3768d"
CHROME=Path("C:/Program Files/Google/Chrome/Application/chrome.exe")


def identity(r):
    data=feed(r)
    # Review tooling records the build it checks; it is not part of the HTML bundle.
    built=r.seal(UI_BUILD,B_SHA,"site",sources=False)
    for k,h in built["source_hashes"].items():
        if k not in ("experiments/linyi_lane_scale/preview.py","experiments/linyi_lane_scale/browser.py",
                      "experiments/linyi_lane_scale/figures.py"):
            check(r.m["source_hashes"].get(k)==h,"build input changed "+k)
    file=r.get(UI_BUILD,"交付/"+NAME)
    check(digest(file)==read(r.get(UI_BUILD,"build.json"))["sha256"],"HTML mismatch")
    return file,read(data)


def pictures(page,folder,widths,take=True):
    folder.mkdir(parents=True,exist_ok=True)
    sizes={}
    for w in widths:
        page.set_viewport_size({"width":w,"height":1030 if w>580 else 880})
        for i in range(4):
            page.locator(f"[data-tab='{i}']").click()
            page.evaluate("window.scrollTo(0,0)")
            page.mouse.move(1,1)
            name=f"{w}-{i}"
            sizes[name]=page.evaluate("""()=>({width:document.body.scrollWidth,
                height:document.documentElement.scrollHeight,
                excess:[...document.querySelectorAll("button,section,.metric,dd,.tools,.quote,.plot,nav,footer")]
                    .filter(x=>x.scrollWidth>x.clientWidth+2).map(x=>(x.className||x.tagName)+':'+x.innerText.slice(0,16)),
                short:[...document.querySelectorAll("select")].filter(e=>{
                    if(!e.getClientRects().length)return false
                    const c=document.createElement("canvas").getContext("2d")
                    c.font=getComputedStyle(e).font
                    return c.measureText(e.selectedOptions[0].innerText).width+30>e.clientWidth+2
                }).map(e=>e.id)})""")
            if take and w in (1366,390):
                page.screenshot(path=folder/(name+".png"),animations="disabled",full_page=True)
    return sizes


def main():
    with Run("preview","preview",extra=FILES,offline=True) as r, sync_playwright() as sync:
        p,_=identity(r)
        browser=sync.chromium.launch(executable_path=CHROME,headless=True)
        page=browser.new_page(offline=True,device_scale_factor=.8)
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(p.as_uri())
        page.wait_for_selector("nav button",timeout=9000)
        sizes=pictures(page,r.private,[1366,390,320,768,1024,1440])
        dump(r.out/"preview.json",dict(sizes=sizes,errors=errors))
        browser.close()
        check(not errors,"browser error")
        r.note(str([k for k,x in sizes.items() if x["excess"] or x["short"] or int(k.split("-")[0])<x["width"]]))


if __name__=="__main__":
    main()
