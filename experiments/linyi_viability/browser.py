"""Checks against archived audit receipts, offline, by UI controls."""
import sys
import csv
from collections import Counter
from playwright.sync_api import sync_playwright,expect
from .archive import Run,check,digest,dump,read,ROOT,UI
from .web import FILES,NAME,feed
from .tables import source
from experiments.linyi_automation import browser_check as runtime

DEPS=FILES+[ROOT/"experiments/linyi_automation/browser_check.py","preview.py","browser.py",*UI.glob("*.*")]


def fmt(n,signed=False):
    return ("+" if signed and n>0 else "")+f"{n/100:,.2f}"


def verify(path,f,folder,quick=False):
    status=Counter()
    calls=[]
    errors=[]
    dims={}
    with sync_playwright() as motor:
        browser=motor.chromium.launch(executable_path=runtime.CHROME,headless=True)
        version=browser.version
        page=browser.new_page(offline=True,accept_downloads=True,viewport={"width":1440,"height":1000})
        page.set_default_timeout(6500)
        page.on("pageerror",lambda exc:errors.append(str(exc)))
        page.on("request",lambda req:calls.append(req.url.partition(":")[0]))
        page.goto(path.as_uri(),wait_until="load")
        page.wait_for_selector("nav")
        page.keyboard.press("Tab")
        check(page.evaluate("document.activeElement.tagName==='BUTTON'"),"keyboard access")
        def click(attr,key):
            page.locator(f'button[data-{attr}="{key}"]').click()
        def val(label,s):
            expect(page.locator("#"+label)).to_have_text(str(s))
        def save_csv(code):
            with page.expect_download() as d:
                page.locator("#export").click()
            target=folder/(code+".csv")
            d.value.save_as(target)
            with target.open(encoding="utf-8-sig",newline="") as stream:
                data=list(csv.reader(stream))
            check(all(len(x)==len(data[0]) for x in data),code)
            status["downloads"]+=1
            return [dict(zip(data[0],values,strict=True)) for values in data[1:]]
        for width in ([1440,390] if quick else [1440,1024,768,390,320]):
            page.set_viewport_size({"width":width,"height":950})
            for ix in range(3):
                click("tab",ix)
                w=page.evaluate("document.documentElement.scrollWidth")
                check(w==width,"body overflow")
                dims[f"{width}-{ix}"]=w
                check(not page.evaluate("""[...document.querySelectorAll('h1,h2,h3,.cards button,.hero strong,.line b,.kv dd,.filters')].some(el=>el.clientWidth>0&&el.scrollWidth>el.clientWidth+1)"""),"clipped values")
                if width in (1440,390) and not quick:
                    page.screenshot(path=folder/f"screen-{width}-{ix}.png",full_page=True)
        page.set_viewport_size({"width":1366,"height":910})
        click("tab",0)
        for d in ("1","30"):
            click("span",d)
            base=f["windows"][d]
            for k in ("D2","N1","D1","N2"):
                click("arm",k)
                p=base["pairs"][k]
                s=base["cases"][k]
                meta=f["sensitive"][d]["arms"][k]
                val("gain",fmt(p["gain"],True))
                val("loaded",f'{s["own"]} / {s["trips"]} 次')
                val("sim",fmt(p["gain"],True)+" 元")
                val("fix",fmt(p["fixed"]["noRebatch"],True)+" 元")
                status["comparisons"]+=1
                if not quick or k=="N2":
                    for q in meta["events"]:
                        click("day",q["day"])
                        expect(page.locator("#detail h3").first).to_contain_text(
                            dict(NO_DECLARATION="无候选",NOT_READY="备妥晚于叫车",ATTACHED="已加装")[q["cause"]])
                        status["events"]+=1
                        for z,c in enumerate(("Bdirect","ifOneHour","ifTwoHours","ifMidnight")):
                            click("early",z)
                            val("prior",fmt(q[c]))
                            status["waits"]+=1
                    cap=meta["feeCap"]
                    for unit in ([cap,cap+1] if cap is not None else [1000]):
                        click("fee",unit)
                        val("sim",fmt(p["gain"]-unit*s["own"],True)+" 元")
                        val("fix",fmt(p["fixed"]["noRebatch"]-unit*s["own"],True)+" 元")
                        status["prices"]+=1
                    data=save_csv(d+k)
                    check(len(data)==len(meta["events"]) and all(
                         row["机会日"]==str(v["day"]) and int(row["B星分"])==v["Bdirect"]
                         and row["固定其他班次增益分"]==str(v.get("frozen",""))
                         and row["本仓票离场秒"]==str(v.get("release",""))
                         and row["较委托晚秒"]==str(v.get("shift",""))
                         for row,v in zip(data,meta["events"],strict=True)),"wrong visit export")
        click("tab",1)
        selected={}
        for x in f["stats"]:
            if quick and (x["clock"]!="EXT" or x["scope"]!="ALL" or x["length"]!=17500):
                continue
            for field,k in (("basis","clock"),("scope","scope")):
                if selected.get(k)!=x[k]:
                    page.locator("#"+field).select_option(x[k])
                    selected[k]=x[k]
            if x["length"]!=selected.get("length"):
                click("len",x["length"])
                selected["length"]=x["length"]
            click("side",x["side"])
            val("maxA",fmt(x["maxA"]))
            val("maxDirect","未定义" if x["maxDirect"] is None else fmt(x["maxDirect"]-x["fee"],True))
            val("okA",x["target"])
            if "gainMax" in x:
                val("cash",fmt(x["gainMax"],True)+" 元")
                data=save_csv("terms"+str(x["length"]))
                check(len(data)==8 and int(data[6]["相对委托增益上界分"])==x["gainMax"]
                      and int(data[6]["净运费上界分"])==x["maxA"] and data[-1]["作业后余款上界分"]=="",
                      "export certificates")
            status["conditions"]+=1
        click("tab",2)
        for batch in f["rights"]["contracts"]:
            click("batch",batch["batch"])
            expect(page.locator("#batch")).to_contain_text(batch["batch"])
            if batch["caps"]:
                expect(page.locator("#caps")).to_contain_text(fmt(batch["caps"]["keepResidual"]["target"]))
            else:
                expect(page.locator("#caps")).to_have_count(0)
            status["rights"]+=1
        data=save_csv("rights")
        check(len(data)==6 and all(row["批次"]==b["batch"] and int(row["B星分"])==b["direct"]["B*"]
              for row,b in zip(data,f["rights"]["contracts"],strict=True)),"rights export")
        page.reload()
        val("gain",fmt(f["windows"]["30"]["pairs"]["N2"]["gain"],True))
        check(not page.evaluate("localStorage.length||sessionStorage.length"),"state persisted")
        browser.close()
    check(not errors and calls and all(s=="file" for s in calls),"network requests or rendering errors")
    return dict(chrome=version,viewport=dims,checks=dict(status),network=0,faults=len(errors),sha=digest(path))


def run(site):
    with Run("browser","browser "+site,DEPS,site=site) as r:
        path=r.get(site,"交付/"+NAME,"site")
        book=source(r)
        check(digest(path)==read(r.get(site,"build.json"))["sha256"] and book==read(feed(r)),"feed identity")
        r.note("Offline checks of both periods, visits, all financial screens, exports and narrow widths")
        result=verify(path,book,r.private)
        dump(r.out/"browser.json",result)


if __name__=="__main__":
    run(sys.argv[1])
