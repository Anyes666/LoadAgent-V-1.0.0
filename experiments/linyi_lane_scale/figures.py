"""Create and render each publication figure. Fail on clipped or overlapping labels."""
from .archive import Run,DOC,copy,check,dump,digest
from .preview import sync_playwright,CHROME,FILES,identity
from .charts import figures

BR="RUN_20261216_102533_browser"
BROWSER_SHA="60870530e48f902aef974b63f3974205ef13bad4a823dd56c849c6bc8f9f0bea"


def prior(r):
    file,data=identity(r)
    # This plot driver is written after browser acceptance and records that manifest's digest.
    reviewed=r.seal(BR,BROWSER_SHA,"browser",sources=False)
    for k,h in reviewed["source_hashes"].items():
        if k!="experiments/linyi_lane_scale/figures.py":
            check(r.m["source_hashes"].get(k)==h,"browser input changed "+k)
    return file,data


def main():
    with Run("charts","figures",extra=FILES,renderer="Chrome offline, SVG") as r:
        _,feed=prior(r)
        graphics=figures(feed)
        checks={}
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=CHROME,headless=True)
            page=browser.new_page(offline=True,viewport={"width":1120,"height":820},device_scale_factor=1)
            for name,svg in graphics.items():
                file=r.out/"figures"/name
                file.parent.mkdir(exist_ok=True)
                with file.open("x",encoding="utf8",newline="\n") as f:
                    f.write(svg)
                page.goto(file.as_uri())
                checks[name]=page.evaluate("""async()=>{
                  await document.fonts.ready
                  const rects=[...document.querySelectorAll('text')].map(el=>el.getBBox())
                  const box=document.documentElement.viewBox.baseVal
                  let errors=[]
                  rects.forEach((r,i)=>{
                   if(r.x<0||r.y<0||r.x+r.width>box.width||r.y+r.height>box.height) errors.push([i,-1])
                   rects.slice(0,i).forEach((q,j)=>{
                    if(q.x+q.width>r.x+1&&r.x+r.width>q.x+1&&q.y+q.height>r.y+1&&r.y+r.height>q.y+1)
                        errors.push([i,j])
                   })
                  })
                  return {labels:rects.length,errors}
                }""")
                page.locator("svg").screenshot(path=r.private/(name+".png"))
                checks[name]["sha256"]=digest(file)
            browser.close()
        dump(r.out/"check.json",checks)
        check(all(v["labels"]>=15 and not v["errors"] for v in checks.values()),"inspect chart labels")
        for name in graphics:
            dst=DOC/"figures"/name
            if not dst.exists():
                copy(r.out/"figures"/name,dst)
            check(digest(dst)==checks[name]["sha256"],"unrelated graphic")
        r.note("All four charts generated and rendered")


if __name__=="__main__":
    main()
