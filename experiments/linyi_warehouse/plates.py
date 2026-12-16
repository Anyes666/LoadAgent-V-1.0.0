"""Render original figures from synthetic test goods and two sealed machine assemblies only."""
import gzip
import json
import subprocess
from playwright.sync_api import sync_playwright
from experiments.linyi_automation.browser_check import CHROME, RENDER_FLAGS
from .batch import Trial, HERE, ROOT, AUTO, check, read, dump, digest
from . import chain


def scenes():
    for c in ("BAG","DRUM","LONG","PANEL","COIL","ODD"):
        yield c.lower(),dict(area="rig",carrier=c,step="FORM_TRANSFER",f=.53)
    for name,op,q in (("pick","PICK",.363),("seat","PICK",.982),("secure","FIX",.87),
                      ("lift","TRANSFER",.355),("handoff","TRANSFER",.562),("land","TRANSFER",.88)):
        yield "rig_"+name,dict(area="rig",carrier="DRUM",step="FORM_"+op,f=q)
    for code,c in (("box","PALLET"),("drum","DRUM")):
        for stage,q,label,lens in [(1,.48,"present","跟随"),(1,.98,"rest","跟随"),
               (2,.20,"insert","底架"),(2,.39,"travel","跟随"),(2,.46,"door","门端"),
               (2,.51,"wide","全景"),(2,.68,"seat","跟随"),(2,.90,"return","全景")]:
            yield code+"_"+label,dict(area="port",carrier=c,step=stage,f=q,lens=lens)


def run(t):
    a,_,m=t.upstream(t.cfg["native"],["building.json"])
    d,_,_=t.upstream(t.cfg["dock"],["cycles/native_traces.jsonl","summary.json"])
    # Synthetic 400 × 300 × 260 cartons for a single layer, without importing cohort traces.
    t.m["stage"]="synthetic box"
    gauges=chain.probe(t.private/"probe",[(400,300,260,9)])
    check(gauges["passed"]==1,"test unit fault")
    with gzip.open(t.private/"probe"/gauges["trace_file"],"rt",encoding="utf8") as f:
        rows=[json.loads(line) for line in f]
    with (d/"cycles/native_traces.jsonl").open(encoding="utf8") as f:
        cycles=[v for v in map(json.loads,f) if v["sample"]["group"]=="revised"]
    data=dict(templates=read(a/"building.json")["templates"],specs=read(HERE/"carriers.json"),
              scene={"geom":read(AUTO/"scene.json")["geom"]},traces=rows,
              dock=cycles,loads=read(d/"summary.json")["loadS"])
    dump(t.private/"geometry.json",data,True)
    t.m["stage"]="offline browser plates"
    page_path=t.private/"frame.html"
    with (t.private/"build.log").open("xb") as f:
        subprocess.run(["node",str(HERE/"plates.mjs"),str(t.private/"geometry.json"),str(page_path)],check=True,
            cwd=ROOT,stdout=f,stderr=f,timeout=90)
    frames={}
    errors=[]
    out=t.out/"figures"
    out.mkdir()
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(CHROME),headless=True,args=RENDER_FLAGS)
        page=browser.new_page(viewport={"width":1040,"height":620},offline=True)
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.on("request",lambda r:errors.append("network") if r.url.startswith(("http://","https://")) else None)
        page.goto(page_path.as_uri())
        for name,v in scenes():
            state=page.evaluate("(v)=>window.show(v)",v)
            page.evaluate("()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(true))))")
            path=out/(name+".png")
            page.screenshot(path=str(path))
            check(path.stat().st_size>16000 and not errors,"render "+name)
            frames[name]=dict(view=v,state=state,sha256=digest(path))
        browser.close()
    check(len(frames)==28 and len({a["sha256"] for a in frames.values()})==len(frames),"duplicate figure")
    dump(t.out/"plates.json",dict(origin="SYNTHETIC TEST UNITS ONLY",errors=errors,frames=frames))
    print(len(frames),"synthetic views",flush=True)


if __name__=="__main__":
    cfg=read(HERE/"parents.json")
    files=[p for p in (ROOT/"src/linyiWarehouse").rglob("*") if p.is_file()]
    files+=[p for p in (ROOT/"src/linyiAutomation").rglob("*") if p.is_file()]
    files+=[HERE/f for f in ("chain.py","precision.py","PrecisionTrace.java.txt","ChainProbe.java.txt","carriers.json",
            "plates.py","plate-entry.js","plates.mjs","teaching-source.mjs","parents.json")]
    files+=[ROOT/k for k in ("src/centre3d/contactShadow.ts","package-lock.json","tests/test_linyi_warehouse_fixture.mjs")]
    with Trial("plates","plates",dict(native=cfg["native"],dock=cfg["dock"],synthesis=True),files) as t:
        run(t)
