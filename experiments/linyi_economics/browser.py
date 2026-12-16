"""Drive the shipped file, with no network and no workspace server."""
from itertools import product
import sys
from playwright.sync_api import sync_playwright, expect
from experiments.linyi_automation import browser_check as runtime
from .archive import Run, UI, ROOT, read, dump, check, digest
from .web import FILES, NAME, feed, TABLE
from .exports import policies

DEPS=FILES+[ROOT/"experiments/linyi_automation/browser_check.py","preview.py","browser.py",*UI.glob("*.*")]


def verify(path,f,folder,quick=False):
    files=folder/"downloads"
    files.mkdir()
    requests=[]
    errors=[]
    visible={}
    checked=dict(books=0,refunds=0,windowCells=0,downloads=0,exclusions=0,sources=0)
    with sync_playwright() as engine:
        browser=engine.chromium.launch(executable_path=runtime.CHROME,headless=True)
        page=browser.new_page(offline=True,accept_downloads=True,viewport=dict(width=1366,height=1000))
        page.set_default_timeout(6000)
        page.on("request",lambda r:requests.append(r.url.partition(":")[0]))
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.on("console",lambda e:errors.append(e.text) if e.type=="error" else None)
        page.goto(path.as_uri())
        page.wait_for_selector("nav button")
        page.keyboard.press("Tab")
        check(page.evaluate("document.activeElement.tagName==='BUTTON'"),"keyboard order")
        def choice(name,j):
            page.locator(f"#{name} button").nth(j).click()
        def tab(k):
            page.locator(f"button[data-tab='{k}']").click()
        def val(key,value):
            expect(page.locator("#"+key)).to_have_text(str(value),timeout=1700)
        def money(fen):
            return f"{fen/100:,.2f}"
        def download(key):
            with page.expect_download() as data:
                page.locator(f"button[data-file='{key}']").click()
            obj=data.value
            name=obj.suggested_filename
            check(name in f["exports"] and name.startswith(key+"_"),"wrong CSV")
            dest=files/name
            obj.save_as(dest)
            check(dest.read_text(encoding="utf-8-sig")==f["exports"][name] and
                  dest.read_bytes().startswith(bytes([239,187,191])), "download content")
            checked["downloads"]+=1
        def snapshots(w):
            page.set_viewport_size(dict(width=w,height=960))
            for n in range(4):
                tab(n)
                check(page.locator("h1").is_visible(),"tab not visible")
                page.evaluate("window.scrollTo(0,0)")
                layout=page.evaluate("""() => [document.documentElement.scrollWidth,
                    ...Array.from(document.querySelectorAll('.stat strong,.band b,.line b,.brand, h1, nav button'))
                    .filter(e=>e.scrollWidth>e.clientWidth+1 && e.clientWidth>0).map(e=>e.tagName)]""")
                check(layout==[w],"clipped layout "+str((w,n,layout)))
                visible[f"{w}-{n}"]=layout[0]
                if not quick and w in (1366,390):
                    page.mouse.move(0,0)
                    page.screenshot(path=folder/f"screen-{w}-{n}.png",full_page=True)
        val("diff","198,515.92")
        variants=policies(f["book"])
        for row,(w,a,v) in zip(variants,product(("salary","paidS"),("all","exclude","none"),("topup","topup60","topup0"))):
            for name,value in (("wait",a),("base",v),("pay",w)):
                page.select_option("#"+name,value)
            for key,idx in (("ext",6),("local",7),("diff",8)):
                val(key,f"{float(row[idx]):,.2f}")
            checked["books"]+=1
        page.click("#reset")
        val("diff","198,515.92")
        val("waitDiff","84,073.94 元")
        download("05")
        download("06")
        tab(1)
        for k,t in enumerate(f["fleet"]):
            choice("fleet",k)
            lot=f["batches"][t["best"]-1]
            for pct in (0,37,100):
                page.locator("#refund").fill(str(pct))
                returned=lot["refunded"]*pct//100
                val("actual",money(returned))
                val("extra",money(t["fee"]+lot["ownChange"]-lot["avoided"]-returned)+" 元")
                checked["refunds"]+=1
            group=next(q for q in f["batches"] if q["states"][k]!="OK")
            page.select_option("#day",str(group["day"]))
            page.select_option("#point",str(group["id"]))
            expect(page.locator("#blocked")).to_be_visible()
            expect(page.locator("#refund")).to_be_disabled()
            check(not page.locator("#extra").count(),"blocked group receives credit")
            checked["exclusions"]+=1
            page.click("#resetBlocked")
        download("09")
        download("11")
        tab(2)
        for s,d,p,g in product(range(2),repeat=4):
            for name,ix in (("scope",s),("direction",d),("shape",p),("gate",g)):
                choice(name,ix)
            candidates=[r for r in f["robust"] if r["scope"]==("STANDARD" if s else "STRICT") and
                    r["group"]==("SENDER" if d else "STOP") and r["shape"]==("ONE" if p else "FREE")]
            key="floorTarget" if g else "floorZero"
            val("windowRemaining",f'{candidates[4][key]:,} 个窗口')
            val("windowCeiling",money(candidates[4]["bestStar"]))
            matrix=page.locator("#screen tbody").evaluate("el=>Array.from(el.rows,r=>Array.from(r.cells,c=>c.innerText))")
            for z,line in zip(candidates,matrix,strict=True):
                check(line[1:]==[f"{z[k]:,}" for k in ("net","cheaper","pre",key)]+[money(z["bestStar"])],
                      "window cells")
                checked["windowCells"]+=5
        download("13")
        download("14")
        tab(3)
        for sel in (1,0):
            choice("auth",sel)
            for i,r in enumerate(f["source"]["ladder"]):
                expect(page.locator(f"[data-scope='{i}']")).to_have_text(
                       f'{r["strict" if sel else "total"]["tickets"]:,} 票')
                checked["sources"]+=1
        download("01")
        for w in ((1366,390) if quick else (1366,1024,768,390,320)):
            snapshots(w)
        if not quick:
            # Perturb the in-memory document on a fresh offline visit, never the original.
            page.add_init_script("""Object.defineProperty(window.crypto.subtle,'digest',
                {value:async()=>new Uint8Array(32).buffer})""")
            page.reload()
            page.wait_for_selector("#root[role=alert]")
            check(not page.locator("nav").count(),"digest failure did not stop")
        version=browser.version
        browser.close()
    check(not set(requests)-{"file","data","blob"} and not errors,"unexpected network or browser error "+str(errors)[:200])
    return dict(sha=digest(path),chrome=version,checks=checked,viewport=visible,externalRequests=0,
                errors=0,rejectedFakeDigest=not quick)


def run(tag):
    with Run("browser","browser "+tag,DEPS,site=tag) as r:
        path=r.get(tag,"交付/"+NAME,"site")
        data=read(feed(r))
        check(digest(path)==read(r.get(tag,"build.json"))["sha256"],"wrong HTML")
        result=verify(path,data,r.private)
        for f in (r.private/"downloads").glob("*.csv"):
            check(digest(f)==digest(r.get(TABLE,"tables/"+f.name,"tables")),"CSV bytes")
        dump(r.out/"browser.json",result)


if __name__=="__main__":
    run(sys.argv[1])
