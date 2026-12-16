"""Offline Chromium verification against the reviewed PLE ledger and native clock."""
import sys
from importlib.metadata import version
from playwright.sync_api import sync_playwright, expect
from experiments.linyi_automation.browser_check import CHROME
from .archive import Run, read, dump, check, digest, UI
from .web import NAME
from . import review

def levels(stream,ledger,events,t):
    counts=[0]*7
    for (start,_),a,e in zip(stream,ledger,events,strict=True):
        if t<start:
            continue
        for k,end in enumerate([e[5],e[6]+8,a["ready"],a["originRelease"],a["exit"],a["proxy"]]):
            if t<end:
                counts[k]+=1
                break
        else:
            counts[6]+=1
    return counts

def priced(s,src,unit,pos,pay):
    q,=[p for p in s["account"]["prices"] if (p["group"],p["mechanism"],p["position"],p["level"])==
        (src,unit,pos,"q50")]
    f=s["account"]["finances"]
    return [q["rosterBalanceFen"],q["directBalanceFen"],
            q["rosterBalanceFen"]+f["rosterFen"]-f["allRolesFen"]][pay]

def stamp(s):
    return f"第{s//86400+1}天 {s//3600%24:02d}:{s//60%60:02d}:{s%60:02d}"

def verify(site,replay,validation,lot,confirmed,screen,previous):
    batch=f"browser {site} {replay} {validation} {lot} {confirmed} {screen} {previous}"
    with Run("browser",batch,["browser.py","review.py","final_view.py","web.py",*UI.glob("*.*")],
             site=site,revision=2) as r:
        p,folder,bm=r.source(site,"site",["交付/"+NAME,"build.json"])
        _,v,rm=r.source(replay,"replay",["feed.json"])
        _,_,d1=r.source(previous,"replay",["replay.json"])
        q,w,vm=r.source(validation,"validation",["summary.json"])
        _,m,_=r.source(lot,"lots",["model.json"])
        c,cw,cm=r.source(confirmed,"confirmation",["summary.json","sides.json","details.json"])
        _,_,sm=r.source(screen,"screen",["windows.json"])
        pagefile=folder/"交付"/NAME
        check(bm["data_hash"][replay]==r.m["data_hash"][replay] and
              rm["data_hash"][confirmed]==r.m["data_hash"][confirmed] and
              rm["data_hash"][screen]==cm["data_hash"][screen]==r.m["data_hash"][screen] and
              rm["data_hash"][previous]==r.m["data_hash"][previous] and
              d1["data_hash"][validation]==sm["data_hash"][validation]==r.m["data_hash"][validation] and
              vm["data_hash"][lot]==d1["data_hash"][lot]==cm["data_hash"][lot]==r.m["data_hash"][lot] and
              digest(v/"feed.json")==read(p/"build.json")["payload"] and
              digest(pagefile)==read(p/"build.json")["sha256"],"wrong offline source")
        cases=read(q/"summary.json")["cases"]
        actual=read(c/"summary.json")["cases"]
        sides=read(c/"sides.json")["cases"]
        diffs=read(c/"details.json")["contrasts"]
        supplier_checks=0
        stream=read(m/"model.json")["stream"]
        errors=[]
        checks=0
        charts=0
        trace=0
        paytests=0
        def require(condition,label):
            nonlocal checks
            check(condition,label)
            checks+=1
        def button(name):
            return page.get_by_role("button",name=name,exact=True)
        def click(name):
            button(name).click()
        def select(name,key):
            page.get_by_label(name,exact=True).select_option(str(key))
        def text(key):
            return page.get_by_test_id(key).inner_text().strip()
        def cash(key,fen):
            require(text(key)==f"{fen/100:,.2f}",key)
        def fit():
            require(page.evaluate("document.documentElement.scrollWidth<=innerWidth"),"page overflow")
            require(not page.locator("body").get_by_text("NaN",exact=False).count() and
                    "undefined" not in page.locator("body").inner_text(),"missing UI data")
        def slide(name):
            page.screenshot(path=str(r.private/(name+".png")),animations="disabled",full_page=True)
        def days(d):
            click("首日" if d==1 else str(d)+" 天")
        with sync_playwright() as wright:
            b=wright.chromium.launch(headless=True,executable_path=str(CHROME))
            ctx=b.new_context(offline=True,locale="zh-CN",service_workers="block",viewport=dict(width=1440,height=980))
            page=ctx.new_page()
            page.on("request",lambda req:errors.append("http") if req.url.split(":")[0] in ("http","https","ws","wss") else None)
            page.on("pageerror",lambda exc:errors.append(type(exc).__name__))
            page.on("console",lambda msg:errors.append(msg.type) if msg.type=="error" else None)
            page.set_default_timeout(8000)
            r.note("Validate exact HTML from file, common input and full invoice by scenario")
            page.goto(pagefile.as_uri())
            expect(page.get_by_test_id("balance")).to_be_visible(timeout=20000)
            fit()
            slide("account")
            require(page.get_by_label("查看情景").input_value()=="ID","strict default")
            for code,s in actual.items():
                days(s["days"])
                select("查看情景",s["id"])
                cash("balance",s["account"]["finances"]["netRosterFen"])
                require(text("kpi2")=="0" and text("kpi1")=="100.00%" and
                        text("kpi0")==f"{s['n']:,}","D2 coverage and departures")
                values=page.locator(".invoice .line b").all_inner_texts()
                def cents(num):
                    return round(float(num.replace("− ","-").replace(",",""))*100)
                require(len(values)==9 and sum(map(cents,values[:-1]))==cents(values[-1]),"income-cost")
                fit()
            slide("operating")
            for src in ("single","all","single_matched","legacy"):
                select("车费样本",src)
                for unit in ("billable","tonne","m3"):
                    select("外购计价",unit)
                    for pos in ("purchase","carrier_requirement"):
                        select("费率依据",pos)
                        for labor in range(3):
                            select("人工",labor)
                            a,balance=[priced(actual["30_"+k],src,unit,pos,labor) for k in ("EXT","ID")]
                            cash("balance",balance)
                            cash("difference",abs(balance-a))
                            paytests+=1
            click("恢复主账")
            click("查承运方费用下界")
            slide("partner")
            r.note("All carrier bounds, fixed and relaxed clocks, two catalogs and two loading partitions")
            options=[["按原时刻","48 小时内自定"],["宽松合并","三类分运"],["只收回车费","另加 3,000 元"],["五种候选车","仅 13 米及以下"]]
            state=[0,0,0,0]
            for code,s in actual.items():
                days(s["days"])
                select("查看情景",s["id"])
                a=sides[code]
                ref=a["supply"]
                cash("side0",ref["paidFen"])
                cash("side1",ref["budgetFen"])
                for j in range(16):
                    mask=j^(j>>1)
                    for k,choices in enumerate(options):
                        value=(mask>>k)&1
                        if value!=state[k]:
                            click(choices[value])
                            state[k]=value
                    flex,segregated,goal,limit=state
                    kind="to13" if limit else "all"
                    pricing="target" if goal else "cost"
                    if flex:
                        bound=a["flex"][kind+("_segregated" if segregated else "_mixed")]
                        value=bound[pricing+"FloorFen"]
                    else:
                        bound=ref["profiles"][kind][pricing]["tests"]["segregated" if segregated else "departure"]
                        value=bound["salesFloorFen"]
                    cash("side2",value)
                    cash("gap",abs(value-ref["budgetFen"]))
                    require(text("tripsFloor")==f"{bound['vehiclesAtLeast']:,} 车次","fleet count")
                    require(("超预算" in text("verdict"))==(value>ref["budgetFen"]),"supplier status")
                    supplier_checks+=1
                    if code=="30_ID" and state==[1,1,1,0]:
                        slide("segregated")
                fit()
            click("核对货物准入")
            slide("gates")
            for code,s in actual.items():
                days(s["days"])
                select("查看情景",s["id"])
                cash("premium",s["evidence"]["surcharge"]["25"])
                prepared=s["queuing"]["jobs"]["REPACK"]
                require(text("preparation")==f"{prepared:,} / {prepared:,} 票","D2 fallback or zero preparation")
                cash("unlimited",284209)
                if s["id"]!="EXT":
                    z=diffs[str(s["days"])][s["id"]]["full"]
                    cash("costChange",z["netChangeFen"])
                    cash("uniform",z["fullPayrollNetChangeFen"])
            click("经营核算")
            click("修正前")
            for code,s in cases.items():
                days(s["days"])
                select("查看情景",s["id"])
                cash("balance",s["account"]["finances"]["netRosterFen"])
                require(text("kpi0")==f"{s['n']:,}" and text("kpi1")==f"{100*s['scan48']/s['n']:.2f}%","demand and time")
                x=s["business"]["measures"]["net_margin_fen"]
                require(text("kpi2")==("不适用" if not s["own"] else f"{x['meet']} / {x['n']}"),"trip count")
                fit()
            click("核算全量外购")
            require(page.get_by_label("查看情景").input_value()=="OUT","rate navigation")
            click("核算同线方底")
            r.note("Exercise 72 combinations on the 30-day reference, both invoice and difference")
            for src in ("single","all","single_matched","legacy"):
                select("车费样本",src)
                for unit in ("billable","tonne","m3"):
                    select("外购计价",unit)
                    for pos in ("purchase","carrier_requirement"):
                        select("费率依据",pos)
                        for labor in range(3):
                            select("人工",labor)
                            a,c=[priced(cases["30_"+k],src,unit,pos,labor) for k in ("OUT","SQ")]
                            cash("balance",c)
                            cash("difference",abs(c-a))
                            paytests+=1
            click("恢复主账")
            cash("balance",cases["30_SQ"]["account"]["finances"]["netRosterFen"])
            slide("thirty")
            click("查看整车作业")
            data={}
            r.note("Check all 13 truck plans and each physical unloading step")
            for d in [30,14,7,1]:
                days(d)
                key=f"{d}_SQ.json"
                a=read(r.pin(key,w/key,vm["private_hashes"][key]))
                data[d]=a["trips"]
                for j,t in enumerate(a["trips"]):
                    select("整车车次",j)
                    cash("truckMargin",t["net_margin_fen"])
                    cash("truckDirect",t["net_after_direct_fen"])
                    cells=t["load_plan"]["placements"]
                    remaining={i+1 for i in range(len(cells))}
                    for leg in [None,*t["legs"]]:
                        if leg:
                            click(leg["stop"][-3:]+" 卸毕")
                            remaining-={i+1 for i,cell in enumerate(cells) if int(cell["order_id"]) in leg["drop"]}
                        require(text("units")==f"剩余 {len(remaining)} / {len(cells)} 个单元","units")
                        labels=page.locator(".deck g[role=button]").evaluate_all("els=>els.map(x=>x.getAttribute('aria-label'))")
                        require(labels==["货位"+str(i)+(" 在车" if i in remaining else " 已卸") for i in range(1,len(cells)+1)],
                                "cell status")
                    require(not remaining,"unload")
                    charts+=1
            click("整车离仓")
            slide("truck")
            click("货位1 在车")
            click("查这票的作业时间")
            first=int(data[1][0]["load_plan"]["placements"][0]["order_id"])
            require(text("order")==f"到货序号 {first+1}","cross reference")
            slide("sequence")
            click("查看严格准入下的这票货")
            require(text("order")==f"到货序号 {first+1}" and page.get_by_label("查看情景").input_value()=="ID",
                    "strict same order")
            require("待补申报" in text("gate"),"physical veto")
            slide("correctedTicket")
            click("修正前")
            for label in ("隔离委托","专项委托","备货后委托","普通委托","整车直卸"):
                click(label)
                require(label in page.locator(".flow>section .bar small").first.inner_text(),"path")
            click("开局")
            click("开始回放")
            expect(page.get_by_label("回放时刻",exact=True)).not_to_have_value("0")
            click("暂停回放")
            r.note("Independent replay at cutoff, last exit and endpoint, using job starts from AnyLogic")
            native=None
            for code,s in {**cases,**actual}.items():
                if code=="1_EXT":click("联合筛查")
                revised=code in actual
                ref,folder=(cm,cw) if revised else (vm,w)
                d=s["days"]
                days(d)
                select("查看情景",s["id"])
                if s["native"]!=native:
                    native=s["native"]
                    _,records,_=review.pull(r,native,"corrected" if revised else "departure")
                    require(ref["data_hash"][native]==r.m["data_hash"][native],"different native run")
                e=records[s["id"]]["events"]
                key=code+".json"
                if not code.endswith("_SQ"):
                    r.pin(key,folder/key,ref["private_hashes"][key])
                ledger=read(folder/key)["ledger"]
                page.get_by_label("到货序号",exact=True).fill(str(s["n"]))
                click("定位")
                require(text("order")==f"到货序号 {s['n']}" and text("clock")==stamp(ledger[-1]["ready"]),"ticket clock")
                require(not button("下一票").is_enabled(),"last order")
                click("上一票")
                click("下一票")
                for label,t in [("开局",0),("收货截止",d*86400),("末票发车",max(x["exit"] for x in ledger)),
                                ("全部到站代理",max(x["proxy"] for x in ledger))]:
                    click(label)
                    require(text("clock")==stamp(t),"time selection")
                    counts=levels(stream[:len(ledger)],ledger,e,t)
                    for k,val in enumerate(counts):
                        require(text("stage"+str(k))==f"{val:,}","stage "+str(k))
                    require(text("arrived")==f"{sum(counts):,} / {len(ledger):,} 票已到场","intake conservation")
                    require(text("departed")==f"{counts[5]+counts[6]:,} 票","departure conservation")
                    trace+=1
                fit()
            click("核验依据")
            click("修正前")
            for d in [1,7,14,30]:
                days(d)
                cash("costChange",cases[f"{d}_SQ"]["account"]["finances"]["netRosterFen"]-
                     cases[f"{d}_OUT"]["account"]["finances"]["netRosterFen"])
            slide("evidence")
            click("定位作业时间")
            require(text("order")=="到货序号 1","evidence navigation")
            for width in [1024,780,390,360]:
                page.set_viewport_size(dict(width=width,height=844))
                click("经营核算")
                click("联合筛查")
                for tab in ["经营核算","承运核算","作业回放","核验依据","旧车复盘"]:
                    click(tab)
                    fit()
                    if width==390 and tab=="经营核算":
                        slide("mobile")
                    if width==390 and tab=="旧车复盘":
                        button("货位1 在车").press("Enter")
                        require(button("查这票的作业时间").is_visible(),"keyboard")
                        slide("deckPhone")
            require(not errors,"offline network or page error")
            dump(r.out/"browser.json",dict(status="PASS",site=site,replay=replay,validation=validation,lot=lot,
                sha256=digest(pagefile),checks=checks,windows=len(cases)+len(actual),corrected=confirmed,rateChanges=paytests,carrierCases=supplier_checks,
                tripChecks=charts,replayCheckpoints=trace,browser=b.version,playwright=version("playwright"),
                widths=[1440,1024,780,390,360],networkOrErrors=errors))
            b.close()

if __name__=="__main__":
    verify(*sys.argv[1:])
