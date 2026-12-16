"""Exercise the exact offline file and compare DOM counters against independent ledgers."""
import sys
from importlib.metadata import version
from playwright.sync_api import sync_playwright, expect
from experiments.linyi_automation.browser_check import CHROME
from .archive import Run,check,dump,read,digest
from .web import NAME


def verify(site,replay,review):
    with Run("browser",f"browser {site} {replay} {review}",["browser.py","web.py"],site=site) as r:
        _,vs,build=r.source(site,"site",["交付/"+NAME,"build.json"])
        _,vf,book=r.source(replay,"replay",["feed.json"])
        pub,_,review_record=r.source(review,"review",["summary.json"])
        p=vs/"交付"/NAME
        check(build["inputs"][replay]["sha256"]==r.m["data_hash"][replay] and
              book["inputs"][review]["sha256"]==r.m["data_hash"][review] and
              digest(vf/"feed.json")==build["data_hash"][replay+"/feed.json"],"site chain")
        cases=read(pub/"summary.json")["cases"]
        errors=[]
        checks=0
        def require(ok,field):
            nonlocal checks
            check(ok,field)
            checks+=1
        def slide(name):
            page.screenshot(path=str(r.private/(name+".png")),animations="disabled",full_page=True)
        def click(name):
            page.get_by_role("button",name=name,exact=True).click()
        def num(key,value):
            txt=page.get_by_test_id(key).inner_text().replace(",","")
            require(int(txt)==value,key)
        def cash(key,val):
            shown=float(page.get_by_test_id(key).inner_text().replace(",",""))
            require(abs(shown-val/1e6)<=.00501,key)
        def no_overflow():
            require(page.evaluate("document.documentElement.scrollWidth<=innerWidth"),"horizontal page overflow")
        with sync_playwright() as w:
            b=w.chromium.launch(headless=True,executable_path=str(CHROME))
            ctx=b.new_context(offline=True,locale="zh-CN",service_workers="block",viewport=dict(width=1440,height=940))
            page=ctx.new_page()
            page.on("request",lambda req:errors.append("http") if req.url.split(":")[0] in ("http","https","ws","wss") else None)
            page.on("pageerror",lambda exc:errors.append(type(exc).__name__))
            page.on("console",lambda msg:errors.append(msg.type) if msg.type=="error" else None)
            page.set_default_timeout(10000)
            r.note("Offline file startup, time controls and trace")
            page.goto(p.as_uri())
            expect(page.get_by_test_id("arrived")).to_be_visible(timeout=20000)
            no_overflow()
            slide("overview")
            click("播放")
            expect(page.get_by_label("仿真时钟")).not_to_have_value("0")
            click("暂停")
            click("到末尾")
            click("最近叫车 ↗")
            expected=cases["30_B3"]["cut"]["called"]-1
            require(int(page.get_by_label("选择车次").input_value())==expected,"latest trip")
            click("下一车")
            click("上一车")
            page.get_by_label("选择车次").select_option("0")
            slide("trip")
            click("逐票追溯")
            page.get_by_label("处置路径").select_option("OLD")
            expect(page.get_by_test_id("matches")).to_have_text("1 / 940")
            click("下一票")
            click("上一票")
            page.get_by_label("处置路径").select_option("MISS")
            expect(page.get_by_test_id("matches")).to_have_text("1 / 5")
            page.get_by_label("检索票号").fill("NO_SUCH_ID")
            expect(page.get_by_test_id("matches")).to_have_text("0 / 0")
            page.get_by_label("检索票号").fill("")
            page.get_by_label("处置路径").select_option("ORDINARY")
            page.get_by_text("趟装车记录",exact=False).click()
            expect(page.get_by_label("选择车次")).to_be_visible()
            r.note("Compare every cutoff, final state and both contribution views")
            for key,s in cases.items():
                click("经营回放")
                click(str(s["days"])+" 天")
                page.get_by_label("发车规则").select_option(s["arm"][1])
                click("收货期")
                c=s["cut"]
                for j,k in enumerate(["total","sent","punctual"]):
                    num("metric"+str(j),s[k])
                cash("metric3",s["sums"]["contribution_fen"])
                num("arrived",s["total"])
                for i,k in enumerate(("outside","inside","departed","handed")):
                    num("flow"+str(i),c[k])
                num("punctual",c["departed_on_time"])
                click("含清场")
                for i,x in enumerate((0,0,s["sent"],s["handed"])):
                    num("flow"+str(i),x)
                num("punctual",s["punctual"])
                click("成本核算")
                cash("cash2",s["sums"]["contribution_fen"])
                click("合计运费")
                cash("cash2",s["sums"]["declared_contribution_fen"])
                no_overflow()
            slide("account")
            page.set_viewport_size(dict(width=390,height=844))
            for screen in ("经营回放","发车台账","成本核算","逐票追溯"):
                click(screen)
                no_overflow()
            page.get_by_label("处置路径").select_option("MISS")
            require(page.get_by_label("处置路径").bounding_box()["width"]>170,"mobile select")
            slide("mobile")
            click("经营回放")
            slide("phone")
            require(not errors,"console or network")
            dump(r.out/"browser.json",dict(status="PASS",site=site,replay=replay,review=review,
                sha256=digest(p),checks=checks,observations=12,browser=b.version,playwright=version("playwright"),
                desktop="1440x940",phone="390x844",networkOrErrors=errors))
            b.close()


if __name__=="__main__":
    verify(*sys.argv[1:])
