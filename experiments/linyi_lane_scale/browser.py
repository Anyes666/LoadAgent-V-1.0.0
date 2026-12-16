"""User-level evidence for the byte-identical offline HTML, including invalid inputs."""
from decimal import Decimal,ROUND_HALF_UP
from .archive import Run,check,digest,dump
from .preview import FILES,CHROME,sync_playwright,identity,pictures


def money(x,sign=False):
    if x is None:
        return "—"
    value=(Decimal(x)/100).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    return ("+" if x>0 and sign else "")+f"{value:,.2f}"


def verify(file,f,folder,full=True):
    folder.mkdir(parents=True,exist_ok=True)
    errors=[]
    schemes=[]
    checked=dict(routes=0,lines=0,grid=0,offers=0,jointRates=0,downloads=0)
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=CHROME,headless=True)
        page=browser.new_page(offline=True,accept_downloads=True,device_scale_factor=.85,
                              viewport={"width":1366,"height":1000})
        page.set_default_timeout(5500)
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.on("request",lambda req:schemes.append(req.url.partition(":")[0]))
        page.on("console",lambda msg:errors.append(msg.text[:120]) if msg.type=="error" else None)
        page.goto(file.as_uri())
        page.wait_for_selector("nav button")
        def select(k,v):
            page.locator("#"+k).select_option(str(v))
        def get(k):
            return page.locator("#"+k).inner_text()
        def tab(i):
            page.locator("[data-tab='"+str(i)+"']").click()
        def eq(k,value):
            result=get(k)
            if result!=value:
                page.wait_for_timeout(60)
                result=get(k)
            check(result==value,f"{k} expected {value} got {result}")
        eq("avg","2,687.03")
        eq("peak","8,801.00")
        page.locator("button[aria-label=下一天]").click()
        check("第 2 天" in page.locator(".detail").inner_text(),"day inspection")
        page.locator("button[aria-label=上一天]").click()
        page.locator("summary").focus()
        page.keyboard.press("Enter")
        check(page.locator("details").get_attribute("open") is not None,"keyboard")
        page.keyboard.press("Enter")
        if full:
            for i,route in enumerate(f["network"]):
                select("route",route["code"])
                for place in route["points"]+([route["code"]] if len(route["points"])>1 else []):
                    select("point",place)
                    pool=("B","S1","S","B1")[i%4]
                    mm=f["tariffs"][i%5]["length"]
                    step=(1,2,7)[i%3]
                    for name,value in zip(("pool","truck","cadence"),(pool,mm,step)):
                        select(name,value)
                    x,=[a for a in f["locations"] if a["location"]==place]
                    y,=[a for a in f["matrix"] if a["location"]==place and a["pool"]==pool and a["length"]==mm]
                    avg=x[pool]["net"]
                    eq("avg",money(Decimal(avg)/30) if x[pool]["initial"] else "—")
                    eq("needed",money(Decimal(y["fee"]+300000)/step))
                    if place=="L12-P03":
                        eq("peak","—")
                        check(not page.locator(".plot").count(),"no fabricated bars")
                    checked["routes"]+=1
            page.locator("[data-lane=L11]").click()
            select("pool","S1")
            select("truck",17500)
            eq("ceiling","2,479.52")
            select("point","L11-P02")
            eq("ceiling","2,479.52")
            page.locator(".round").click()
            eq("avg","2,687.03")
        tab(1)
        eq("profit","130,249.25")
        for k,item in f["ledger"]["lane"].items():
            page.locator("[data-account='"+k+"']").click()
            eq("line-profit",money(item["preSalaryContributionFen"],True))
            checked["lines"]+=1
        tab(2)
        eq("prob-threshold","76.60%")
        for retained,breakEven in ((0,883153),(53720,829433)):
            select("deduct",retained)
            eq("parity",money(breakEven))
            for delta in (-1,0,1):
                page.locator("#offer").fill(f"{(breakEven+delta)/100:.2f}")
                eq("change",money(delta,True))
                checked["offers"]+=1
            for invalid in ("-1","1.345","无限",""):
                page.locator("#offer").fill(invalid)
                eq("change","—")
        eq("all-success","+74.36")
        eq("all-fail","-243.41")
        for r in (f["reserved"]["grid"] if full else f["reserved"]["grid"][-3:]):
            for key,name in (("mode","mode"),("refund","refundPct"),("lag","noticeLagS"),("extra","extraEachEndS")):
                select(key,r[name])
            eq("prob-threshold","—" if r["strictBps"] is None else money(r["strictBps"])+"%")
            eq("all-success",money(r["successFen"],True))
            eq("all-fail",money(r["failureFen"],True))
            eq("missing",str(r["late"])+" / "+str(r["missing"])+" 票")
            if r["failureFen"] is None:
                eq("expected","—")
            else:
                expect=9*r["successFen"]+r["failureFen"]
                eq("expected",money(Decimal(expect)/10,True))
            checked["grid"]+=1
        tab(0)
        tab(2)
        check(page.locator("#extra").input_value()=="300","tab state")
        select("mode","SHARED")
        select("refund",100)
        select("extra",0)
        select("lag",0)
        page.locator("#prob").fill("7660")
        eq("expected","正，低于 1 分")
        page.locator("#prob").press("ArrowLeft")
        eq("expected","-0.03")
        united=f["joint"]["conditions"]
        for case in united["targets"]:
            select("leftover",case["retained"])
            select("handling",case["transfer"])
            floor=case["rate"]
            eq("lower","≥ "+money(floor))
            for guard in ("local","combined"):
                select("joint-ledger",guard)
                top=united[guard]["maximumRateFenPerBillableTonne"]
                eq("upper","≤ "+money(top))
                eq("common",money(floor)+" 至 "+money(top) if floor<=top else "无交集")
                for q in (floor-1,floor,floor+1,top-1,top,top+1):
                    page.locator("#unit-quote").fill(f"{q/100:.2f}")
                    first="底货自运确定更省" if q>=floor else "底货自运未必更省"
                    second="所选账本不亏" if q<=top else "所选账本会亏"
                    eq("trial",first+"，"+second)
                    checked["jointRates"]+=1
        for invalid in ("-1","1.345","无限",""):
            page.locator("#unit-quote").fill(invalid)
            eq("trial","请填非负单价，最多两位小数" if invalid else "单价待试算")
        tab(3)
        for i,(name,expected) in enumerate(sorted(f["exports"].items()),1):
            if not full and i not in (1,9,19,24,25,26):
                continue
            with (folder/"downloads.log").open("a",encoding="utf8") as log:
                log.write(str(i)+" "+name+" "+str(errors)+"\n")
            # Separate independent user gestures to avoid browser download throttling.
            page.wait_for_timeout(200)
            with page.expect_download(timeout=10000) as down:
                page.locator(f"[data-save='{i}']").click()
            dl=down.value
            check(dl.suggested_filename==name and dl.path().read_bytes()==expected.encode("utf8"),
                  "table not identical "+name)
            checked["downloads"]+=1
        page.reload()
        page.wait_for_selector("nav button")
        sizes=pictures(page,folder,[1366,390,320,768,1024,1440] if full else [1366,390],full)
        dump(folder/"dimensions.json",sizes)
        for name,v in sizes.items():
            check(v["width"]<=int(name.split("-")[0]) and not v["excess"] and not v["short"],
                  "layout "+name+" "+str(v))
        page.emulate_media(reduced_motion="reduce")
        check(page.evaluate("getComputedStyle(document.querySelector('button')).transitionDuration")=="0s",
              "reduced motion")
        if full:
            html=file.read_text(encoding="utf8")
            import re
            bad=folder/"invalid.html"
            tag='data-sha="'+'0'*64+'"'
            broken,n=re.subn(r'data-sha="[0-9a-f]{64}"',tag,html,count=1)
            check(n==1 and broken!=html and not bad.exists(),"mutation")
            with bad.open("x",encoding="utf8") as f0:
                f0.write(broken)
            page.goto(bad.as_uri())
            page.get_by_text("数据校验没有通过").wait_for()
            check(not page.locator("nav").count(),"corrupt data remained active")
        check(schemes and set(schemes)=={"file"} and not errors,"local only and console clean")
        version=browser.version
        browser.close()
    return dict(checked,html=digest(file),browser=version,offline=True,requests=schemes,errors=errors,
                layouts=len(sizes),negativePayload=full,reducedMotion=True,keyboard=True,dimensions=sizes)


def main():
    with Run("browser","browser",extra=FILES,offline=True,case="full") as r:
        file,feed=identity(r)
        r.note("Chrome offline, test price, controls, all conditional outcomes, table bytes")
        data=verify(file,feed,r.private/"audit")
        dump(r.out/"browser.json",data)
        r.note("Offline browser evidence "+str(data["layouts"]))


if __name__=="__main__":
    main()
