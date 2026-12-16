"""Real file:// entry checks. No web server, persisted login, downloads or network outside the controlled run."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta
from decimal import Decimal
import json
import re
import subprocess
from playwright.sync_api import sync_playwright, expect
from experiments.linyi_automation.browser_check import CHROME, RENDER_FLAGS
from .batch import AUTO, HERE, ROOT, Trial, read, digest, check, dump

ORDER=("PALLET","BAG","DRUM","LONG","PANEL","COIL","ODD")
VIEWS=["设备作业回放","整仓进度","运单追溯","车次核算","情景对照"]
EXPECT_STAGES=("ADMIT DWS FEED CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN".split(),
               "FORM_SETUP FORM_PICK FORM_FIX FORM_TRANSFER".split())

def stamp(s):
    if s is None:return ""
    return (datetime(2026,4,1)+timedelta(seconds=int(s))).strftime("%m-%d %H:%M:%S")


def number(x):
    return int(re.search(r"[0-9,]+",x).group().replace(",",""))


def integer(s):return None if s=="" else int(s)


def bill_rows(rows,data,tag,ids=None):
    raw=data["runs"][tag]
    wanted={o["id"]:o for o in raw["orders"] if ids is None or o["id"] in ids}
    check(len(rows)==len(wanted) and {r[1] for r in rows}==set(wanted),"order CSV cardinality")
    goods={b["id"]:b for b in data["model"]["tickets"]}
    for r in rows:
        o=wanted[r[1]]
        src=goods[r[1]]
        fee=data["fees"][r[1]]
        z=data["accounts"][tag]["orders"][r[1]]
        check(r[:7]==[tag,o["id"],src["stop"],str(src["pieces"]),str(src["weightG"]),
              str(src["declaredMm3"]),stamp(o["scan"])] and r[7]==stamp(o["exit"]),"order quantities, times")
        check(r[8]==("留置" if o["exit"] is None else "超时离场" if o["exit"]-o["scan"]>172800 else "按时离场")
              and r[10]==(o["holdArea"] or "") and r[11]==(o["trip"] or ""),"order status")
        check(list(map(integer,r[12:19]))==[z["ageAtCutS"],z["dwellS"],z["overdueS"],None,fee["freightFen"],
              fee["reportedTicketFen"],fee["settledLineFen"]],"unknowns or amounts lost")
        check(r[30:]==[str(z["exposureAtCutS"]),str(z["directOperatorS"])],"order horizon and crew")
        if o["exit"] is not None:
            check(sum(int(x or 0) for x in r[19:30])==o["exit"]-o["scan"],"CSV elapsed seconds")
        else:
            check(all(not v for v in r[22:30]),"held order assigned later costs")


def vehicle_rows(rows,data,tag):
    raw=data["runs"][tag]
    wanted={v["id"]:v for v in raw["trips"]}
    check(len(rows)==len(wanted) and {r[1] for r in rows}==set(wanted),"vehicle CSV cardinality")
    for r in rows:
        t=wanted[r[1]]
        z=data["accounts"][tag]["trips"][r[1]]
        check(r[0]==tag and r[2]==t["stop"] and r[4].split("|")==t["orders"] and
              list(map(int,r[5:8]))==[len(t["units"]),t["grossG"],t["outerMm3"]],"vehicle members")
        check(r[8:13]==[stamp(t[k]) for k in ("ready","arrive","check","back","exit")],"truck milestones")
        check(list(map(integer,r[13:22]))==[z[k] for k in ("truckWaitS","cargoWaitS","dockQueueS","outsideWaitS",
              "freightFen","maxQuoteFen","vehicleQuoteFen","grossProxyFen","reportedVehicleGrossFen")],"truck CSV amount")
        check(r[22]==stamp(z["proxyArrival"]) and r[23]==str(z["historicalN"]) and
              r[27]==stamp(z["proxyReceiptNoQueue"]) and int(r[28])==z["sharedOperatorS"] and
              int(r[29])==z["tareG"] and int(r[31])==z["waitingForOfferS"],"receiving or crew exposure")
        check(sum(int(r[n]) for n in [13,15,16])+45+t["exit"]-t["back"]==t["exit"]-t["arrive"],"vehicle wait ledger")


def verify(t,offline):
    folder,private,m=t.upstream(offline,["build.json","app/临沂整仓仿真.html","app/设备交接三维联调.html","replay.json"])
    html=private/"app/临沂整仓仿真.html"
    packets=private/"replay.json"
    build=read(folder/"build.json")
    data=read(packets)
    latest=read(HERE/"selection.json")
    check(digest(html)==build["sha256"] and build["content_sha256"]==digest(packets)
        and data["proof"]["run"]==latest["whole"],"offline chain")
    check(all(digest(ROOT/k)==sha for k,sha in m["source_hashes"].items() if k.startswith("src/linyiWarehouse/")),
          "UI source changed after build")
    _,where,whole=t.upstream(latest["whole"])
    src=t.pin("engine_ledger",where/whole["native"]/"result.json",
              whole["private_hashes"][whole["native"]+"/result.json"])
    check(data["runs"]==read(src) and data["proof"]["result"]==digest(src),"ledger equality")
    t.m.update(native_parent=whole["run_id"],offline=offline)
    t.m["stage"]="trajectory and instance matrix readback"
    with (t.private/"kinematics.log").open("xb") as f:
        subprocess.run(["node",str(HERE/"motion_review.mjs"),str(packets),str(t.out/"motion.json")],cwd=ROOT,
           timeout=150,stdout=f,stderr=f,check=True)
    motion=read(t.out/"motion.json")
    check(motion["source"]==digest(packets) and motion["renderChecks"]==454,"frame source")
    t.m["environment"].update(node=motion["node"])
    screenshots=t.private/"screens"
    downloads=t.private/"csv"
    screenshots.mkdir()
    downloads.mkdir()
    errors=[]
    warnings=Counter()
    diagnostics=[]
    requests=[]
    report=dict(offline=offline,html=build["sha256"],payload=build["content_sha256"],native=data["proof"],
        ledgerEqual=True,checks=[],sizes=[],screens=0,motionSteps=0,porterChecks=0,downloads=0,
        screenshotPrivacy="CONTROLLED_ONLY",scenarios={},cuts=0,softwareFallback=False,hashRejection=False)
    def mark(label):
        t.m["stage"]=label
        report["checks"].append(label)
        print(label,flush=True)
    def listen(page,expect_gl=True):
        page.set_default_timeout(15000)
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.on("request",lambda r:requests.append(r.resource_type) if r.url.startswith(("http://","https://","ws://","wss://")) else None)
        def console(msg):
            if msg.type=="error":
                if not expect_gl and ("WebGL" in msg.text or "context" in msg.text.lower()):
                    warnings["disabled_webgl"]+=1
                else:errors.append(msg.text[:320])
            if msg.type=="warning":
                text=msg.text
                label=("gpu_readback" if "ReadPixels" in text else
                       "gl_context_limit" if "Too many active WebGL contexts" in text else
                       "gl_disabled" if not expect_gl and "WebGL" in text else
                       "local_download" if "download" in text.lower() else "other")
                warnings[label]+=1
                diagnostics.append([t.m["stage"],label,text[:420]])
        page.on("console",console)
    def shot(label,full=False):
        page.wait_for_timeout(140)
        page.screenshot(path=str(screenshots/(label+".png")),full_page=full,animations="disabled")
        report["screens"]+=1
    def tab(n):
        page.locator("nav button").nth(n).click()
        expect(page.locator("h1")).to_have_text(VIEWS[n])
    def label(name):
        return page.locator('[aria-label="'+name+'"]').first
    def draw():
        canvas=page.locator(".viewport canvas").first
        expect(canvas).to_be_visible()
        page.wait_for_timeout(85)
        check(not page.locator(".viewport [role=status]").count(),"GL renderer inactive")
        check(canvas.evaluate("c=>c.width>200&&c.height>140"),"empty canvas")
    def download(prefix):
        with page.expect_download() as dload:
            page.locator(".heading button.primary").click()
        file=downloads/(prefix+".csv")
        dload.value.save_as(str(file))
        check(file.read_bytes().startswith(b"\xef\xbb\xbf"),"CSV BOM")
        with file.open(encoding="utf-8-sig",newline="") as f: headers,*rows=csv.reader(f)
        check(all(len(r)==len(headers) for r in rows),"invalid CSV width")
        report["downloads"]+=1
        return rows
    def stage(code):
        page.locator('button[data-op="'+code+'"]').click()
        expect(page.locator(".viewport")).to_have_attribute("data-step",code)
        report["motionSteps"]+=1
    def width():
        return page.evaluate("()=>document.documentElement.scrollWidth<=window.innerWidth")
    def cut(n,tag):
        page.locator(".markers button").nth(n).click()
        t0=int(label("整仓时钟").input_value())
        row=data["runs"][tag]
        clocks=[0,86400,172800,259200,max(max(a["decision"] for a in row["orders"]),
             max(tr["exit"] for tr in row["trips"]),259200)]
        check(clocks[n]==t0,"observation time")
        active=[o for o in row["orders"] if o["scan"]<=t0]
        departed=[o for o in active if o["exit"] is not None and o["exit"]<=t0]
        held=[o for o in active if o["hold"] is not None and o["hold"]<=t0]
        exposure=sum(min(t0,o["exit"] or t0)-o["scan"]>172800 for o in active)
        want=[len(active),len(departed),len(held),exposure]
        current=page.locator(".flow-sum b[data-testid]").all_inner_texts()
        check([number(x) for x in current]==want,"UI time cut reconciliation")
        check(sum(map(number,page.locator(".timeline .legend b").all_inner_texts()))==len(active),"pipeline count")
        waiting=[o for o in active if o["decision"]<=t0 and o["reserved"] is not None and t0<o["reserved"]]
        check(sum(map(number,page.locator("[data-lack]").all_inner_texts()))==len(waiting),"whole order wait")
        stocks={}
        for tm,k,delta,balance,bid in row["stock"]:
            if tm<=t0:stocks[k]=balance
        got=page.locator("[data-stock]").evaluate_all("els=>Object.fromEntries(els.map(e=>[e.dataset.stock,parseInt(e.innerText)]))")
        check(stocks==got,"available carrier units")
        report["cuts"]+=1
    def show_port(index):
        page.locator(".port-open").first.click()
        expect(page.locator(".port")).to_be_visible()
        expect(page.locator(".port canvas")).to_be_visible()
        owners=["暂存架","横向移载叉" if index else "龙门侧叉","交接面","同步升降滑靴" if index else "装车机货叉","车厢底板"]
        for i,w in enumerate(owners):
            page.locator(".contact-steps button").nth(i).click()
            expect(page.locator(".port-canvas")).to_have_attribute("data-owner",w)
            check(page.locator(".port-static").count()==0,"load renderer fallback")
            report["porterChecks"]+=1
            if i in [1,3] or (index in (0,1) and i in (0,2,4)):shot("装车_%d_%d"%(index,i))
            if i==3:
                page.locator(".port-cams button").last.click()
                shot("底架_%d"%index)
                page.locator(".port-cams button").first.click()
        if not index:
            for j in range(5):page.locator(".port-cams button").nth(j).click()
            label("后一货位").click()
            expect(label("装车货位")).to_have_value("C0004.2")
            page.locator(".contact-steps button").last.click()
            shot("已落托与退叉")
            label("前一货位").click()
        page.keyboard.press("Escape")
        expect(page.locator(".port")).to_have_count(0)
    try:
        with sync_playwright() as engine:
            browser=engine.chromium.launch(executable_path=str(CHROME),headless=True,args=RENDER_FLAGS)
            t.m["environment"].update(browser=browser.version)
            page=browser.new_page(viewport={"width":1440,"height":940},accept_downloads=True,
                                  reduced_motion="reduce",locale="zh-CN")
            listen(page)
            mark("offline entry + SHA-256 + visible model")
            page.goto(html.as_uri())
            expect(page.locator("html")).to_have_attribute("data-verified",digest(packets),timeout=22000)
            expect(page.locator("h1")).to_have_text(VIEWS[0])
            draw()
            shot("首屏")
            expect(label("选择作业单元")).to_have_value("C0004.1")
            with page.expect_popup() as p:
                page.locator(".toolstrip a").click()
            companion=p.value
            listen(companion)
            expect(companion.locator(".verified")).to_have_text("账本与 AnyLogic 一致",timeout=22000)
            check(companion.url==(private/"app/设备交接三维联调.html").as_uri(),"teaching link")
            companion.close()
            mark("seven carrier views + process selection + transfer support")
            for i,k in enumerate(ORDER):
                page.locator(".kindbar button").nth(i).click()
                expect(page.locator(".viewport")).to_have_attribute("data-carrier",k)
                draw()
                check(label("选择作业单元").locator("option").count()==data["accounts"]["BASE"]["summary"]["byCarrier"][k],
                      "unit selection cardinality")
                for action in EXPECT_STAGES[int(i>0)]:
                    stage(action)
                    if action in ("ASSEMBLE","FILM","TRANSFER","FORM_PICK","FORM_TRANSFER"):shot(k+"_"+action)
                if i:
                    page.locator(".ly-fixture-tools button").nth(2).click()
                    page.locator(".ly-fixture-tools button").nth(3).click()
                    label("动作进度").press("End")
                    expect(page.locator(".ly-fixture-status")).to_contain_text("仓位已接收")
                show_port(i)
            page.locator(".kindbar button").first.click()
            for ident,k,expected in [("C0289.5","ISSUE","第 8 托"),("C0329.1","SUPPLY","补入 8 托"),("C0329.1","ISSUE","第 1 托")]:
                label("选择作业单元").select_option(ident)
                stage(k)
                draw()
                expect(page.locator(".footline")).to_contain_text(expected)
                shot("供托_"+expected)
            label("下一单元").click()
            label("上一单元").click()
            expect(label("选择作业单元")).to_have_value("C0329.1")
            label("放大视图").click()
            expect(page.locator(".simulation.full")).to_have_count(1)
            page.keyboard.press("Escape")
            expect(page.locator(".simulation.full")).to_have_count(0)
            label("回到开头").click()
            label("下一工序").click()
            label("上一工序").click()
            label("播放速度").select_option("0.1")
            start=float(label("动作进度").input_value())
            label("播放").click()
            page.wait_for_timeout(800)
            label("暂停").click()
            check(0<float(label("动作进度").input_value())-start<.5,"slow motion")
            mark("repeated port and workcell retirement")
            report["portReopens"]=0
            for j in range(21):
                page.locator(".kindbar button").nth((j+1)%7).click()
                page.locator(".port-open").first.click()
                canvas=page.locator(".port canvas").first
                expect(canvas).to_be_visible()
                check(canvas.evaluate("c=>c.getContext('webgl2')?.isContextLost()===false"),"lost modal canvas")
                page.keyboard.press("Escape")
                expect(page.locator(".port")).to_have_count(0)
                check(page.locator(".viewport canvas").first.evaluate(
                      "c=>c.getContext('webgl2')?.isContextLost()===false"),"lost underlying canvas")
                report["portReopens"]+=1
            mark("six ledgers, five observation instants, capacity and status")
            for s in data["model"]["scenarios"]:
                tag=s["id"]
                m=data["accounts"][tag]["summary"]
                tab(1)
                label("切换情景").select_option(tag)
                expect(page.locator(".warehouse-app")).to_have_attribute("data-scenario",tag)
                for i in range(5):cut(i,tag)
                if tag=="BASE":
                    cut(1,tag)
                    shot("整仓_24h",True)
                    for role in data["accounts"][tag]["resources"]["byRole"]:
                        page.locator('button[data-role="'+role+'"]').click()
                        check(page.locator(".resource-row").count()==data["accounts"][tag]["resources"]["byRole"][role]["capacity"],
                              "resource instance coverage")
                    page.locator('button[data-role="REVIEW"]').click()
                    page.locator(".activity-chart button").nth(5).click()
                    page.locator(".resource button.event").first.click()
                    page.locator(".resource-row .link").first.click()
                    expect(page.locator("h1")).to_have_text(VIEWS[2])
                    tab(1)
                    cut(3,tag)
                    shot("整仓_72h",True)
                tab(2)
                bills=download(tag+"运单")
                bill_rows(bills,data,tag)
                tab(3)
                cars=download(tag+"车次")
                vehicle_rows(cars,data,tag)
                check(len(cars)==m["trips"] and len(bills)==1399,"full export")
                report["scenarios"][tag]={"tickets":len(bills),"trips":len(cars),"timely":m["timely"]}
            mark("filtered CSV, drilldown, bounded price entry, keyboard and reversible navigation")
            label("切换情景").select_option("BASE")
            tab(2)
            label("运单筛选").select_option("OVERFLOW")
            holds={r["id"] for r in data["runs"]["BASE"]["orders"] if r["holdArea"]=="OVERFLOW"}
            bill_rows(download("超出留置"),data,"BASE",holds)
            label("下一页").click();label("上一页").click()
            shot("留置",True)
            label("运单筛选").select_option("")
            label("搜索运单").fill("NOT_VALID_999")
            expect(page.locator(".list-cols.row")).to_have_count(0)
            label("搜索运单").fill("c0004")
            expect(page.locator(".list-cols.row")).to_have_count(1)
            bill_rows(download("单票"),data,"BASE",{"C0004"})
            shot("追溯",True)
            page.locator(".profile .buttons button").first.click()
            expect(label("选择作业单元")).to_have_value("C0004.1")
            page.locator(".detail-links button").last.click()
            expect(page.locator(".profile h2")).to_contain_text("T0148")
            label("搜索车次").fill("T0003")
            expect(page.locator(".list-cols.row")).to_have_count(1)
            rows=data["accounts"]["BASE"]["trips"]["T0003"]
            for value in ["-1","23.456","3e5","1,200","999999999"]:
                label("情景车费").fill(value)
                expect(page.locator(".try-price b")).to_have_text("请输入有效金额")
            for value in ["0","987.65"]:
                label("情景车费").fill(value)
                shown=page.locator(".try-price b").inner_text().replace("−","-").replace("¥","").replace(",","")
                check(Decimal(shown)*100==rows["freightFen"]-Decimal(value)*100,"local quote")
            single=download("单车试算隔离")
            check(len(single)==1 and single[0][19:22]==["","",""],"edited actual cost")
            shot("试算",True)
            label("情景车费").fill("")
            expect(page.locator(".try-price b")).to_have_text("待输入")
            first=page.locator(".load-square").first
            first.focus();first.press("Enter")
            expect(page.locator("h1")).to_have_text(VIEWS[0])
            stage("ASSEMBLE")
            anchor=int(float(label("动作进度").input_value()))
            page.locator(".toolstrip button").first.click()
            check(int(label("整仓时钟").input_value())==anchor,"seek into full clock")
            tab(4)
            rows=download("六情景")
            check(len(rows)==6,"comparison CSV")
            for s,row in zip(data["model"]["scenarios"],rows,strict=True):
                a=data["accounts"][s["id"]]["summary"]
                check(row[0]==s["name"] and list(map(int,row[1:9]))==[1399,a["shipping"]["n"],a["held"]["n"],
                      a["timely"],a["late"],a["trips"],a["cuts"][2]["exited"],a["humanS"]] and row[-1]=="","comparison CSV")
            shot("情景对照",True)
            page.locator(".compare .textlink").nth(1).click()
            expect(label("切换情景")).to_have_value("LEGACY")
            tab(0)
            check(page.locator(".kindbar button:disabled").count()==6,"unavailable family still enabled")
            label("切换情景").select_option("BASE")
            mark("responsive entry, modal and keyboard escape")
            for w,h in [(1280,768),(804,860),(390,844),(320,736)]:
                page.set_viewport_size({"width":w,"height":h})
                for i in range(5):
                    tab(i)
                    check(width(),"horizontal body overflow")
                    if i==0:
                        page.locator(".kindbar button").nth(1).click()
                        draw()
                        page.locator(".port-open").first.click()
                        expect(page.locator(".port")).to_be_visible()
                        check(page.locator(".port").evaluate("d=>d.scrollWidth<=d.clientWidth+1"),"modal width")
                        if w<400:shot("进厢"+str(w))
                        page.keyboard.press("Escape")
                    if i==0 or w==390:shot("宽度%d_%d"%(w,i))
                report["sizes"].append([w,h])
            page.close()
            mark("corrupted embedded ledger is rejected")
            broken=t.private/"bad_hash.html"
            broken.write_text(html.read_text(encoding="utf-8").replace('data-sha="'+digest(packets)+'"',
                              'data-sha="'+'0'*64+'"',1),encoding="utf-8")
            page=browser.new_page()
            listen(page)
            page.goto(broken.as_uri())
            expect(page.locator("#root")).to_contain_text("内嵌回放记录校验失败",timeout=20000)
            check(page.locator("nav").count()==0,"unexpected renderer for bad ledger")
            report["hashRejection"]=True
            browser.close()
            mark("WebGL unavailable, 2D and text fallbacks")
            flat=engine.chromium.launch(executable_path=str(CHROME),headless=True,args=["--disable-webgl","--disable-gpu"])
            page=flat.new_page()
            listen(page,False)
            page.goto(html.as_uri())
            expect(page.locator(".viewport [role=status]")).to_contain_text("平面回放",timeout=20000)
            shot("无WebGL_平面")
            page.locator(".kindbar button").nth(1).click()
            expect(page.locator(".ly-fixture-fallback")).to_be_visible()
            page.locator(".port-open").click()
            expect(page.locator(".port-static")).to_be_visible()
            shot("无WebGL_装车")
            report["softwareFallback"]=True
            flat.close()
        check(len(requests)==len(errors)==0,"unexpected request or renderer failure")
        check(not warnings["gl_context_limit"],"retired WebGL contexts remain active")
        report.update(status="PASS",remoteRequests=len(requests),errors=len(errors),warnings=dict(warnings))
        dump(t.out/"browser.json",report)
        print(report["screens"],"screens,",report["downloads"],"exports,",report["cuts"],"cuts")
    finally:
        dump(t.private/"progress.json",dict(report=report,errors=errors,remote=requests,warnings=dict(warnings),
                                             diagnostics=diagnostics))


if __name__=="__main__":
    a=argparse.ArgumentParser()
    a.add_argument("offline")
    args=a.parse_args()
    files=[HERE/f for f in ("browser_review.py","motion_review.mjs","selection.json")]
    files+=[ROOT/"tests/ts_resolver.mjs"]
    files+=[f for folder in ("src/linyiWarehouse","src/linyiAutomation") for f in (ROOT/folder).rglob("*") if f.is_file()]
    with Trial("browser","browser_review "+args.offline,dict(offline=args.offline,
             method="file readback",network=False,optimization=False),files) as t:
        verify(t,args.offline)
