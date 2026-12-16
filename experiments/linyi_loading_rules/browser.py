"""Regression for the exact HTML with networking disabled. All expected values come from sealed receipts."""
from itertools import product
from .archive import Run,check,read,dump,digest
from .preview import snapshots,SOURCES,identity,sync_playwright,runtime
from .web import feed
from .stress import impact
from .cohorts import source_seal

BUILD="RUN_20261216_030950_site"
SHA="be179acbf5101bffd9d249ac5fb832d0ad0ba1b314b953fcfc3316e295dc2d5b"
FILES=SOURCES+["browser.py"]


def check_site(path,data,work,quick=False):
    traffic=[]
    errors=[]
    downloads=work/"downloads"
    downloads.mkdir()
    total=dict(layout=0,packaging=0,charges=0,windows=0,fill=0,downloads=0,thresholds=0)
    def price(x):
        return f'{x/100:,.2f}'
    def sign(x):
        return ("+" if x>0 else "")+price(x)
    def check_value(key,expected):
        page.wait_for_function("([k,w])=>document.getElementById(k)?.textContent===w",
                             arg=[key,str(expected)],timeout=2100)
    def change(key,value):
        page.locator("#"+key).select_option(str(value))
    def choose(key,value):
        page.locator(f"#{key} [data-key='{value}']").click()
    def set_number(key,n):
        page.locator("#"+key).fill(str(n))
    def tab(k):
        page.locator(f"button[data-tab='{k}']").click()
    def cost(both,pct,d,fee=0):
        choose("ends","yes" if both else "no")
        set_number("seconds",d)
        set_number("refund",pct)
        set_number("newFee",fee)
        a=impact(data["costs"]["visits"],both,d,pct,fee)
        check_value("total",sign(a["allFull"]))
        check_value("direct",sign(a["allDirect"]))
        check_value("wins",str(a["positive"])+" / 5")
        check_value("minBal",price(a["lowest"]))
        total["charges"]+=1
        return a
    with sync_playwright() as sync:
        browser=sync.chromium.launch(executable_path=runtime.CHROME,headless=True)
        page=browser.new_page(offline=True,accept_downloads=True,viewport={"width":1366,"height":985})
        page.set_default_timeout(6000)
        page.on("request",lambda req:traffic.append(req.url.partition(":")[0]))
        page.on("pageerror",lambda err:errors.append(str(err)))
        page.on("console",lambda msg:errors.append(msg.text) if msg.type=="error" else None)
        page.goto(path.as_uri())
        page.wait_for_selector("nav button")
        page.keyboard.press("Tab")
        check(page.evaluate("document.activeElement.dataset.tab")=="0","keyboard access")
        check_value("status","装入条件通过")
        check_value("gain","-5,732.98")
        check_value("step","48 / 48 柱")
        page.locator("#zoom").click()
        check(page.evaluate("document.querySelector('.view').scrollWidth>document.querySelector('.view').clientWidth"),"zoom")
        page.locator("#zoom").click()
        page.locator(".track button").last.click()
        check_value("step","0 / 48 柱")
        page.locator("[aria-label='后一柱']").click()
        check_value("step","1 / 48 柱")
        page.locator(".pallet").nth(4).click()
        check_value("step","5 / 48 柱")
        page.locator("[aria-label='前一柱']").click()
        check_value("step","4 / 48 柱")
        for k in [1,2,3,0]:
            page.locator(".selectors .examples button").nth(k).click()
            if k==1: check_value("status","横向重心越界")
            if k==2: check(page.locator(".pallet path").count()>=1,"stack not shown")
            if k==3: check_value("gain","-5,088.33")
        checks=[(1,3,"S"),(1,3,"P"),(9,1,"P"),(640,4,"C65")]
        if not quick:
            checks+=list(product([1,290,451],range(5),data["layout"]))
        for i,car,k in checks:
            change("batch",i)
            change("truck",car)
            change("mode",k)
            r=data["layout"][k][(i-1)*5+car]
            check_value("gain","未计" if r["save"] is None else sign(r["save"]))
            check(page.locator(".pallet").count()==len(r["plan"]),"pillar count")
            if r["plan"]:
                check_value("step",f'{r["columns"]} / {r["columns"]} 柱')
            total["layout"]+=1
        tab(1)
        for key,row in data["books"].items():
            choose("boxes",key)
            check_value("boxGain",price(row["gain"]))
            check_value("boxProfit",price(row["profit"]))
            total["packaging"]+=1
        tab(2)
        check_value("total","+74.36")
        for row in data["costs"]["grid"]:
            if not quick or row["seconds"] in (0,300) and row["refundPct"] in (0,100):
                marker=cost(row["stage"]=="both",row["refundPct"],row["seconds"])
                check(row==marker,"grid snapshot")
        for row in data["costs"]["bounds"]:
            for gate in ("positive","each","direct","balance"):
                for side in ("before","after"):
                    ref=row[gate][side]
                    if ref["seconds"]<=1800:
                        check(cost(row["stage"]=="both",100,ref["seconds"])==ref,"threshold drift")
                        total["thresholds"]+=1
            for fee in (567,568,1487,1488):
                cost(row["stage"]=="both",100,0,fee)
        for refund in (50,51,68,69):
            cost(True,refund,0)
        page.locator("#reset").click()
        check_value("total","+74.36")
        for k,percent in product(["S","P","R","D60","T120","RT"],[100,95,90]):
            change("shape",k)
            choose("fill",percent)
            rows=[x for x in data["fill"] if x["mode"]==k and x["fill"]==percent]
            check_value("kept",str(sum(bool(r["positions"]) for r in rows))+" / 5 次能装入")
            for row in rows[:1 if quick else 5]:
                change("visit",row["day"])
                check(page.locator(".truck rect").count()==2+len(row["positions"]),"preloaded truck")
                total["fill"]+=1
        tab(3)
        for k,code in product(["STRICT","STANDARD"],["P","D60","D120","T120","C36","C65"]):
            choose("scope",k)
            change("rule",code)
            check_value("remaining",sum(r["floorZero"] for r in data["limits"] if r["mode"]==code and r["scope"]==k))
            total["windows"]+=1
        page.locator("summary").click()
        for file,content in data["exports"].items():
            with page.expect_download() as dl:
                page.locator(f".downloads button[data-export='{file[:2]}']").click()
            p=downloads/dl.value.suggested_filename
            check(p.name==file and p.parent==downloads,"download name")
            dl.value.save_as(p)
            check(p.read_bytes()==content.encode("utf-8-sig"),"download differs "+file)
            total["downloads"]+=1
        page.locator("summary").click()
        tab(0)
        dims=snapshots(page,work,[1366,390] if quick else [1440,1280,1024,820,390,360])
        for k,n in dims.items():
            check(n==[int(k.split("_")[1])],"horizontal clipping "+str((k,n)))
        browser.close()
    check(traffic==["file"] and not errors,"offline "+str((traffic,errors)))
    return dict(checks=total,sha=digest(path),requests=traffic,errors=errors,widths=dims,offline=True)


def run():
    with Run("browser","browser",FILES,offline=True,site=BUILD) as r:
        source_seal(r,BUILD,SHA,"site")
        path=identity(r,BUILD,SHA)
        r.note("Offline layout, booking, receipts and mobile tests")
        proof=check_site(path,read(feed(r)),r.private)
        dump(r.out/"browser.json",proof)
        r.note(str(proof["checks"]))


if __name__=="__main__":
    run()
