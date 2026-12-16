"""Local-only acceptance of actual file, table exports and controlled snapshots."""
import csv,sys
from collections import Counter
from playwright.sync_api import sync_playwright,expect
from .archive import Run,UI,HERE,read,dump,check,ROOT,digest
from .data import resources,rows,DAYS,KEYS,source
from .web import DEPS,NAME
from .screen import runtime

def money(c):
    return f"{c/100:,.2f}"

def cents(page,selector,expected):
    expect(page.get_by_test_id(selector)).to_have_text(money(expected)+(" 元" if selector=="balance" else ""))

def verify(r,site,path):
    cases,e,risk,spec=resources(r)
    scope=read(r.get(read(HERE/"scope.json")["scope"],"contract_scope.json","scope"))["cases"]
    contracts=limits=edges=0
    uniform=buyerCaps=sellerRates=0
    logs=[]
    errors=[]
    requests=[]
    def phases(page,values):
        actual=page.locator("[data-stage]").all_text_contents()
        check([s.replace(",","") for s in actual]==[str(x) for x in values],"phase drift")
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(executable_path=runtime.CHROME,headless=True)
        version=browser.version
        page=browser.new_page(viewport=dict(width=1440,height=980),offline=True,accept_downloads=True)
        page.set_default_timeout(10000)
        page.on("pageerror",lambda error:errors.append(str(error)))
        page.on("request",lambda req:requests.append(req.url.split(":")[0]))
        page.goto(path.as_uri(),wait_until="load")
        page.wait_for_selector(".metrics")
        def tab(n):
            page.locator("nav button").nth(n).click()
        def select(key):
            page.get_by_label("经营模式",exact=True).select_option(key)
        def snap(name):
            page.screenshot(path=r.private/(name+".png"),full_page=True)
        def good_width():
            check(page.evaluate("document.documentElement.scrollWidth<=window.innerWidth"),"viewport overflow")
        def move_slider(selector,value):
            page.get_by_label(selector,exact=True).evaluate("""(node,n)=>{
             Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(node,String(n))
             node.dispatchEvent(new Event('input',{bubbles:true})); }""",value)
        def exact_button(label):
            page.get_by_role("button",name=label,exact=True).click()
        snap("overview")
        for d in DAYS:
            exact_button(f"{d}天")
            for mode in KEYS:
                label=f"{d}_{mode}"
                c=cases[label]
                select(mode)
                expect(page.locator("tr.chosen")).to_have_attribute("data-key",mode)
                if mode!="M1":
                    cents(page,"protected",c["account"]["netProtected"])
                tab(1)
                page.wait_for_selector(".phases")
                exact_button("终态")
                expect(page.get_by_test_id("arrivals")).to_contain_text(f"已到 {c['n']:,} / {c['n']:,} 票，已离场 {c['sent']:,} 票")
                final=([0,c["n"],0,0,0,0,0,0] if mode=="M1" else
                       [0,0,c["left"],0,0,0,c["proxyMissing"],c["sent"]-c["proxyMissing"]])
                phases(page,final)
                tab(2)
                if mode!="M1":
                    cents(page,"balance",c["account"]["netProtected"])
                    if label in scope:
                        for key,cell in scope[label]["groups"].items():
                            button=page.get_by_test_id("scope-"+key)
                            expect(button).to_have_text(f"{cell['denied']:,}")
                            button.click()
                            expect(button).to_have_attribute("aria-pressed","true")
                            expect(page.get_by_test_id("scope-short")).to_have_text(f"{cell['denied']:,} 班 · {cell['tickets']:,} 票")
                            contracts+=1
                        for pay in ("salary","fullRoster"):
                            page.get_by_role("checkbox").set_checked(pay=="fullRoster")
                            for loss in (0,1,5):
                                move_slider("应收折损",loss*100)
                                test=scope[label]["ledger"]["cases"][pay+"_"+str(loss)]
                                minimum=test["floor"]
                                expect(page.get_by_test_id("scope-floor")).to_have_text(
                                     "0 至 3,000 元内无解" if minimum is None else money(minimum)+" 元")
                                if minimum is not None:
                                    exact_button("代入临界值")
                                    expect(page.get_by_test_id("scope-balance")).to_have_text(money(test["balance"])+" 元")
                                    if minimum>0:
                                        move_slider("原车已有毛利保证额",minimum-1)
                                        expect(page.get_by_test_id("scope-balance")).to_have_text(money(test["previous"])+" 元")
                                        edges+=1
                                    else:
                                        check(test["previous"] is None,"zero minimum")
                                else:
                                    expect(page.get_by_role("button",name="代入临界值")).to_be_disabled()
                                move_slider("原车已有毛利保证额",297000)
                                expect(page.get_by_test_id("scope-balance")).to_have_text(money(test["grid"]["297000"])+" 元")
                                limits+=1
                        exact_button("还原原账")
                        expect(page.get_by_test_id("scope-balance")).to_have_text(money(c["account"]["netProtected"])+" 元")
                    else:
                        expect(page.locator(".contracts")).to_have_count(0)
                    page.get_by_role("checkbox").check()
                    cents(page,"balance",risk["terms"][label]["terms"]["fullStaff"])
                    page.get_by_role("checkbox").uncheck()
                    exact_button("按量结算")
                    cents(page,"balance",c["account"]["net"])
                    if label in scope:
                        expect(page.get_by_test_id("scope-balance")).to_have_text(money(c["account"]["netProtected"])+" 元")
                    exact_button("统一最低收费")
                    rule=risk["terms"][label]["fixedMinimum"]
                    move_slider("每班最低收费",rule["sellerMinimum"])
                    cents(page,"balance",rule["netAtMinimum"])
                    expect(page.get_by_test_id("losses")).to_have_text("0 班")
                    if rule["sellerMinimum"]>0:
                        move_slider("每班最低收费",rule["sellerMinimum"]-1)
                        expect(page.get_by_test_id("losses")).not_to_have_text("0 班")
                    if rule["buyerMaximum"] is not None:
                        for value,field in ((rule["buyerMaximum"],"netAtBuyerMaximum"),
                                            (rule["buyerMaximum"]+1,"netAboveMaximum")):
                            move_slider("每班最低收费",value)
                            cents(page,"balance",rule[field])
                        buyerCaps+=1
                    uniform+=1
                    if label in risk["quotes"]:
                        exact_button("代入纯按量卖方最低吨价")
                        vendor=risk["quotes"][label]["alreadyMeets"]["seller_min_rate_fen"]
                        expect(page.get_by_test_id("rate")).to_have_text(money(vendor)+" 元")
                        expect(page.get_by_test_id("losses")).to_have_text("0 班")
                        if vendor>0:
                            move_slider("每计费吨价格",vendor-1)
                            expect(page.get_by_test_id("losses")).not_to_have_text("0 班")
                        sellerRates+=1
                    exact_button("还原原账")
                    cents(page,"balance",c["account"]["netProtected"])
                else:
                    page.get_by_text("没有可定价班次",exact=True).wait_for()
                good_width()
                tab(0)
                logs.append(dict(label=label,sent=c["sent"],orders=c["n"],active=c["used"]))
            r.note(f"{d} days: scenario, terminal tally, price and all-position cross-check")
        select("C4E")
        with page.expect_download() as info:
            exact_button("导出对照")
        export=r.private/"export.csv"
        info.value.save_as(export)
        with export.open(encoding="utf-8-sig") as handle:
            series=list(csv.reader(handle))
        check(len(series)==9 and len(series[0])==14,"export shape")
        ref=read(HERE/"diagnosis.json")["rights"]
        quota=read(r.get(ref,"rights.json","rights"))
        for cols in series[1:]:
            line=dict(zip(series[0],cols,strict=True))
            arm=line["模式"].split()[0].replace("-","")
            case=cases["30_"+arm]
            if arm.startswith("C4"):
                check(int(line["限制窗口和日额度时缺班"])==quota["30_"+arm]["combinedShort"] and
                      int(line["相应票数"])==quota["30_"+arm]["affectedTickets"],"quota export")
            value=line["条件结余（元）"]
            check(int(line["已发"])==case["sent"] and int(line["未发"])==case["left"] and
                  round(float(line["补差（元）"])*100)==case["pay"]["topup"] and
                  (round(float(value)*100)==case["account"]["netProtected"] if case["account"] else value==""),
                  "export mismatch")
        exact_button("查看班次回放 →")
        page.wait_for_selector(".phases")
        exact_button("起点")
        phases(page,[0]*8)
        exact_button("播放")
        expect(page.get_by_test_id("stamp")).not_to_have_text("D01 00:00:00")
        exact_button("暂停")
        a,v=rows(r,"30_C4E")
        peak=next(z for z in v if len(z["ids"])>=6)
        seek=peak["cut"]+450
        move_slider("回放时刻",seek)
        stages=Counter()
        for t in a:
            if t["arrival"]<=seek:
                stages[next((i for i,k in enumerate(("scan","handover","cutoff","loadStart","loadEnd","exit","etaProxy"))
                    if t[k] is None or seek<t[k]),7)]+=1
        phases(page,[stages[k] for k in range(8)])
        find=page.get_by_label("搜索票号网点或班次")
        find.fill("B"+str(peak["bus"]))
        expect(page.locator(".pages span").first).to_have_text(f"共 {len(peak['ids'])} 票")
        page.locator("tbody tr button").first.click()
        exact_button("查看同班票")
        snap("replay")
        find.fill("ZZZ")
        page.locator(".empty").wait_for()
        select("A")
        page.get_by_label("按终态筛选").select_option("LEFT")
        expect(page.locator("tbody tr")).to_have_count(6)
        page.locator("tbody tr button").first.click()
        expect(page.locator(".box")).to_contain_text("到期未发")
        snap("timeouts")
        tab(2)
        select("C4E")
        cents(page,"balance",cases["30_C4E"]["account"]["netProtected"])
        snap("pricing")
        x=risk["quotes"]["30_C4E"]["protectedGrid"]
        for rate,money_k in ((x["maxRate"],"netAt"),(x["maxRate"]+1,"netAbove")):
            move_slider("每计费吨价格",rate)
            cents(page,"balance",x[money_k])
        exact_button("还原原账")
        move_slider("应收折损",100)
        cents(page,"balance",risk["terms"]["30_C4E"]["terms"]["netAfterOnePct"])
        exact_button("还原原账")
        exact_button("统一最低收费")
        u=risk["terms"]["30_C4E"]["fixedMinimum"]
        for fee,k in ((u["sellerMinimum"],"netAtMinimum"),(u["buyerMaximum"],"netAtBuyerMaximum"),
                      (u["buyerMaximum"]+1,"netAboveMaximum")):
            move_slider("每班最低收费",fee)
            cents(page,"balance",u[k])
        tab(3)
        expect(page.get_by_test_id("shortage")).to_have_text("201 班 · 697 票")
        snap("evidence")
        for width in (1280,820,390,340):
            page.set_viewport_size(dict(width=width,height=840))
            for n in range(4):
                tab(n)
                page.locator([".choices",".phases",".pricing",".evidence"][n]).wait_for()
                good_width()
                if width==390 and n==0:
                    snap("mobile")
                if width==390 and n==2:
                    snap("contract_mobile")
        browser.close()
        check(not errors and set(requests).issubset({"file","blob","data"}),"network or page error")
        check((contracts,limits)==(96,48) and edges>0,"contract coverage")
        check(uniform==len(risk["terms"]) and sellerRates==len(risk["quotes"]) and
            buyerCaps==sum(v["fixedMinimum"]["buyerMaximum"] is not None for v in risk["terms"].values()),"tariff coverage")
        dump(r.out/"browser.json",dict(coverage=logs,fileHash=digest(path),version=version,requests=dict(Counter(requests)),
              contractScopes=contracts,marginChecks=limits,nearbyCentChecks=edges,
              uniformMinimum=uniform,uniformCeiling=buyerCaps,tonneSeller=sellerRates,
              errors=errors,exportCheck=True,recalculation=True,widths=[1440,1280,820,390,340],offline=True,site=site))

def run(site):
    with Run("browser",f"browser {site}",[*DEPS,"browser.py","screen.py",*UI.glob("*.*"),
            ROOT/"experiments/linyi_automation/browser_check.py"],site=site) as r:
        path=r.get(site,"交付/"+NAME,"site")
        verify(r,site,path)

if __name__=="__main__":
    run(sys.argv[1])
