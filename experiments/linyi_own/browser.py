"""Drive the delivered HTML offline, cross-check the view against independent receipts."""
import csv
import sys
from collections import Counter
from playwright.sync_api import sync_playwright,expect
from .archive import Run,check,digest,dump,read
from .preview import PREVIEW,runtime
from .cohort import cohorts,AUDITS
from .web import proof,NAME


def amt(f,signed=False):
    return ("+" if signed and f>0 else "")+f"{f/100:,.2f}"


def check_file(r,site):
    path=r.get(site,"交付/"+NAME,"site")
    build=read(r.get(site,"build.json","site"))
    check(digest(path)==build["sha256"],"file changed")
    pair,terms,levels=proof(r)
    records=cohorts(r)
    stats=Counter()
    errors=[]
    requests=[]
    widths={}
    with sync_playwright() as engine:
        browser=engine.chromium.launch(executable_path=runtime.CHROME,headless=True)
        version=browser.version
        page=browser.new_page(viewport=dict(width=1440,height=1000),offline=True,accept_downloads=True)
        page.set_default_timeout(15000)
        page.on("pageerror",lambda err:errors.append(str(err)))
        page.on("request",lambda req:requests.append(req.url.split(":")[0]))
        page.goto(path.as_uri(),wait_until="load")
        page.wait_for_selector("nav")
        page.keyboard.press("Tab")
        check(page.evaluate("document.activeElement.tagName==='BUTTON'"),"keyboard focus")
        page.keyboard.press("Enter")
        def tab(n):
            page.locator("nav button").nth(n).click()
        def day(d):
            page.locator(".seg").get_by_text(f"{d} 天",exact=True).click()
        def choose(k):
            page.get_by_label("基础货机会",exact=True).select_option(k)
        def text(key,expected):
            expect(page.get_by_test_id(key)).to_have_text(expected)
        def capture(name):
            page.screenshot(path=r.private/(name+".png"),full_page=True)
        def ensure_width(w,n):
            total=page.evaluate("document.documentElement.scrollWidth")
            widths[f"{w}_{n}"]=total
            check(total<=w,"document overflow")
            check(not page.evaluate("""[...document.querySelectorAll('.stat strong, .bar b, h1, h2, .verdict strong')].some(x=>x.scrollWidth>x.clientWidth+1 && x.clientWidth>0)"""),"text clipped")
        def retrieve(label,key):
            with page.expect_download() as received:
                page.get_by_text(label,exact=True).click()
            file=r.private/(key+".csv")
            received.value.save_as(file)
            with file.open(encoding="utf-8-sig",newline="") as s:
                rows=list(csv.reader(s))
            stats["downloads"]+=1
            return rows
        for d,ss in records.items():
            tab(0)
            day(d)
            r.note(f"{d} d paired views, shocks, shipment search and nine scenarios")
            for mode in ("ROOM","WROOM"):
                tab(0)
                choose(mode)
                a=ss[mode]
                q=pair[str(d)]["pairs"][mode]
                text("gain",amt(q["gain"],True))
                text("balance",amt(a["finance"]["profit"]))
                text("prior",amt(ss[q["prior"]]["finance"]["profit"]))
                text("mixed",f'{a["own"]} / {a["n"]:,}')
                text("fixed",amt(q["fixed"]["noRebatch"],True)+" 元")
                for k,value in q["components"].items():
                    expect(page.locator(f'[data-effect="{k}"]')).to_have_text(amt(value,True))
                stats["pairs"]+=1
                tab(1)
                from .web import TAGS
                visits=read(r.get(TAGS["terms"],f"exposure/{d}_{mode}.json","terms"))
                for index,v in enumerate(visits):
                    page.locator(".tripset button").nth(index).click()
                    for key,risk in v["risk"].items():
                        page.get_by_label("单项压力",exact=True).select_option(key)
                        text("screen",amt(risk["ownB"]))
                        text("cushion",amt(risk["ownB"]-300000,True))
                        stats["carChecks"]+=1
                tab(2)
                for k in ("LOCAL","EXT"):
                    page.get_by_label("本仓扫描时钟",exact=True).select_option(k)
                    for mm,y in levels["capacity"][k]["byVehicle"].items():
                        expect(page.locator(f'[data-floor="{mm}"]')).to_have_text(amt(y["maxFen"]["floor"]))
                        stats["upperChecks"]+=1
            tab(3)
            matrix=retrieve("导出九组对照",f"all{d}")[1:]
            check(len(matrix)==len(ss),"CSV width")
            for row,(id,s) in zip(matrix,ss.items(),strict=True):
                check(row[0].startswith(id+" · ") and row[-1]==format(s["finance"]["profit"]/100,".2f"),"export value")
            tab(4)
            for id,a in ss.items():
                page.get_by_label("台账情景",exact=True).select_option(id)
                text("count",f'{a["n"]:,} 票')
                options=page.get_by_label("处置路径",exact=True)
                options.select_option("own")
                text("count",f'{a["own"]:,} 票')
                options.select_option("fallback")
                text("count",f'{a["back"]:,} 票')
                options.select_option("all")
                stats["ledgers"]+=1
            page.get_by_text("下一页",exact=True).click()
            text("page",f'2 / {-(-ss["WROOM"]["n"]//12):,}')
            page.get_by_text("上一页",exact=True).click()
            box=page.get_by_label("筛选台账",exact=True)
            box.fill("no-such-order")
            text("count","0 票")
            expect(page.get_by_text("导出所选明细",exact=True)).to_be_disabled()
            box.fill("154")
            text("count","1 票")
            box.fill("")
            page.get_by_label("处置路径",exact=True).select_option("own")
            exported=retrieve("导出所选明细",f"tickets{d}")[1:]
            actual=[x for x in read(r.get(AUDITS[d],"tickets/WROOM.json")) if x["trip"]>=0]
            check(len(exported)==len(actual),"missing rows")
            for row,x in zip(exported,actual,strict=True):
                check(row[0]==str(x["i"]+1) and row[1]==x["order"] and int(row[5])==x["net"]
                      and int(row[12])==x["exit"],"exported ledger")
        tab(0)
        choose("WROOM")
        for width in (1440,1100,840,390,320):
            page.set_viewport_size({"width":width,"height":960})
            for i in range(5):
                tab(i)
                if i==4:
                    page.wait_for_selector(".tickets")
                    page.get_by_label("处置路径",exact=True).select_option("own")
                    text("count","5 票")
                if i==1:
                    page.locator(".tripset button").nth(1).click()
                    page.get_by_label("单项压力",exact=True).select_option("prior2h")
                    text("screen","2,960.22")
                    check("-0.00" not in page.locator("body").inner_text(),"negative zero")
                ensure_width(width,i)
                if width in (1440,390):
                    capture(f"page-{width}-{i}")
                stats["responsive"]+=1
        check(not errors and set(requests)=={"file"},"non-local access or script error")
        browser.close()
    dump(r.out/"browser.json",dict(file=digest(path),version=version,errors=len(errors),protocols=Counter(requests),
         offline=True,checks=stats,widths=widths,focus=True))


def run(site):
    with Run("browser","browser "+site,PREVIEW+["browser.py"],site=site) as r:
        check_file(r,site)


if __name__=="__main__":
    run(sys.argv[1])
