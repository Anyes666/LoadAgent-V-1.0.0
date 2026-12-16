from .archive import Run,read,dump,digest,check
from .receipts import book,PLAN
from .browser import FILES,runtime,sync_playwright
from .plots import draw

CHARTS=FILES+["figures.py","plots.py"]


def run():
    with Run("charts","figures",CHARTS,key="frozen 002 / 6800",figures=4) as r:
        data=book(r)
        data["floorExample"]={}
        for k in ("P","C36","C65"):
            row=read(r.get(PLAN,k+".json"))[6]
            check(row["group"]==2 and row["mm"]==6800,"sample")
            data["floorExample"][k]=dict(state=row["state"],rows=row["geom"]["rows"],depth=row["geom"]["depth"])
        stats={}
        with sync_playwright() as api:
            app=api.chromium.launch(executable_path=runtime.CHROME,headless=True)
            page=app.new_page(offline=True,viewport={"width":1200,"height":850},device_scale_factor=.86)
            for key,content in draw(data).items():
                p=r.out/key
                with p.open("xb") as fh: fh.write(content.encode("utf8"))
                page.goto(p.as_uri())
                page.evaluate("document.fonts.ready")
                report=page.evaluate("""() => {
                    const bb=document.querySelector('svg').getBoundingClientRect()
                    const items=Array.from(document.querySelectorAll("text"))
                    const issue=items.filter(t=>{let a=t.getBoundingClientRect()
                        return a.left<0||a.right>bb.right||a.top<0||a.bottom>bb.bottom})
                    const collisions=[]
                    for(let i=0;i<items.length;i++)for(let j=i+1;j<items.length;j++){
                      let a=items[i].getBoundingClientRect(),b=items[j].getBoundingClientRect()
                      if(Math.min(a.right,b.right)-Math.max(a.left,b.left)>1 &&
                         Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>2)collisions.push([i,j])
                    }
                    return {texts:items.length,issues:issue.length,collisions}
                }""")
                page.locator("svg").screenshot(path=r.private/(p.stem+".png"))
                r.note(key+" "+str(report))
                check(report["texts"]>10 and not report["issues"] and not report["collisions"],"diagram overlap")
                stats[key]=dict(**report,sha256=digest(p))
            app.close()
        dump(r.out/"charts.json",dict(files=stats,example=data["floorExample"]))


if __name__=="__main__":
    run()
