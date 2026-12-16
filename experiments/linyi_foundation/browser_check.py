"""Browser checks against a local HTML file. Uses a temporary browser profile, never the daily application."""
import argparse
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from .fixture import ROOT, read, digest, require

CHROME = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
RENDER_FLAGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
SCENES = ("NORMAL","MAINT","HOLD","TRUCK","ARRIVE","SAFETY","ROAD","AGE","BILL")


def verify(file, acceptance, folder, binary):
    folder.mkdir(parents=True, exist_ok=False)
    run = read(acceptance / "原生运行选择.json")["Audit"]
    source = ROOT / "artifacts/linyi_foundation" / run
    meta = read(source / "manifest.json")
    native = source / meta["native"]
    review = read(acceptance / "AnyLogic核对表/逐项核验.json")["scenarios"]
    report = dict(status="FAILED", file=file.name, file_sha256=digest(file), native=run, errors=[],
                  remote_requests=0, checks=[], screenshots={}, cases={}, csv={}, browser={}, sizes=[])
    stage = "startup"
    screen = folder / "截图"
    screen.mkdir()
    p = None

    def mark(name):
        nonlocal stage
        stage = name
        report["checks"].append(name)
        print(name, flush=True)

    def bind(page):
        page.set_default_timeout(18000)
        page.on("pageerror", lambda msg: report['errors'].append(str(msg)[:160]))
        page.on("console", lambda msg: report["errors"].append(msg.text[:160]) if msg.type == "error" else None)
        def request(req):
            if req.url.startswith(("http://","https://","ws://","wss://")):
                report["remote_requests"] += 1
        page.on("request",request)
        page.goto(file.resolve().as_uri())
        expect(page.locator(".verified")).to_have_text("与 AnyLogic 一致",timeout=20000)

    def shot(name, full=False):
        path = screen / (name+".png")
        p.screenshot(path=str(path), full_page=full, animations="disabled")
        report["screenshots"][path.name] = digest(path)

    def b(name):
        return p.get_by_role("button",name=name,exact=True)

    def click(name):
        b(name).click()

    def canvas():
        return p.locator("canvas.model-canvas")

    def target():
        return p.locator('select[aria-label="跟踪对象"]')

    def zoom():
        return float(canvas().get_attribute("data-zoom"))

    def at():
        return float(p.locator(".slider input").input_value())

    def seek(stamp):
        p.locator(".slider input").evaluate("""(el,t)=>{
          Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,String(t))
          el.dispatchEvent(new Event('input',{bubbles:true}))
        }""", stamp)
        expect(p.locator(".slider input")).to_have_value(str(stamp))

    def change(code):
        p.get_by_label('选择情景',exact=True).select_option(code)
        expected=read(native / (code+".json"))
        expect(p.locator(".verified")).to_have_text("与 AnyLogic 一致")
        return expected

    def get_download(name):
        with p.expect_download() as obs:
            click(name)
        item=obs.value
        require(item.failure() is None,"download failed")
        return Path(item.path()).read_bytes()

    def sheet(name,count):
        data=get_download("导出"+name)
        rows=list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        require(len(rows)==count+1 and all(len(v)==len(rows[0]) for v in rows), name+" row count")
        report["csv"][name]={"rows":count,"sha256":sha256(data).hexdigest()}
        return rows

    def viewport(w,h,view):
        p.set_viewport_size({"width":w,"height":h})
        p.evaluate("()=>new Promise(f=>requestAnimationFrame(()=>requestAnimationFrame(f)))")
        dims=p.evaluate("""()=>({
          width:innerWidth,height:innerHeight,extra:document.documentElement.scrollWidth-innerWidth,
          clipped:[...document.querySelectorAll('button,.mast,.clock,.badge,.field,.metrics,.usage,.title-row,.timeline,.paper,.type-tabs')]
            .filter(x=>x.clientWidth && x.scrollWidth>x.clientWidth+2&&!x.classList.contains('target'))
            .map(el=>el.textContent.substring(0,30)).slice(0,6)
        })""")
        report["sizes"].append(dict(view=view,**dims))
        require(dims['extra']==0 and not dims['clipped'],str(dims))

    def run_webgl(browser):
        nonlocal p
        p=browser.new_page(viewport={"width":1440,"height":900}, locale="zh-CN",accept_downloads=True,offline=True)
        bind(p)
        expect(canvas()).to_have_attribute("data-mode","3d")
        expect(canvas()).to_have_attribute("data-view","hall")
        require(at()==2150 and target().input_value()=="T01","opening")
        expect(p.locator(".clock time")).to_have_text("08:35:50")
        require(int(canvas().get_attribute("data-objects"))>=350,"missing bodies")
        shot("01_仓配全景")
        mark("Offline 3D opening, file origin, first vehicle")
        for w,h in [(1920,1080),(1440,900),(1366,768),(1280,720),(1024,768),(900,700),(790,900),
                    (640,700),(410,860),(390,844),(360,820),(320,670)]:
            viewport(w,h,"NORMAL")
            if w==390: shot("11_窄屏现场",True)
        viewport(1440,900,"NORMAL")
        for label,key in (("量检","inlet"),("组托","packing"),("转运","transfer"),("装车","dock"),
                          ("门岗","gate"),("全仓","hall")):
            click(label)
            expect(canvas()).to_have_attribute("data-view",key)
        click("场内标牌")
        require(not p.locator('.pin:visible').count(),"marker toggle")
        click("场内标牌")
        click("搬运通道")
        expect(b("搬运通道")).to_have_attribute("aria-pressed","true")
        click("放大")
        require(zoom()>1,"zoom in")
        click("缩小")
        require(zoom()==1,"zoom out")
        click("垂直俯视")
        expect(b("垂直俯视")).to_have_attribute("aria-pressed","true")
        click("放大场景")
        expect(p.locator(".inspector")).to_have_count(0)
        shot("02_通道俯视")
        p.keyboard.press("Escape")
        expect(p.locator(".inspector")).to_have_count(1)
        click("复位机位")
        click("搬运通道")
        compass=p.locator(".north")
        a=compass.get_attribute("style")
        box=canvas().bounding_box()
        x,y=box['x']+box['width']*.47,box['y']+box['height']*.63
        p.mouse.move(x,y)
        p.mouse.down()
        p.mouse.move(x+90,y+33,steps=4)
        p.mouse.up()
        require(compass.get_attribute("style")!=a,"no camera movement")
        click("复位机位")
        p.locator('.pin[data-code=GRIP]').click()
        expect(target()).to_have_value("GRIP")
        click("车次")
        click("下一个对象")
        expect(target()).to_have_value("T02")
        click("上一个对象")
        click("追踪托批 S001.1")
        expect(target()).to_have_value("S001.1")
        click("跟随本托货物")
        expect(canvas()).to_have_attribute("data-view","follow")
        mark("Responsive geometry, pin selection, pan, zoom, projection and follow")
        click("回到开班")
        require(at()==0,"reset")
        click("下一事件")
        require(at()==24,"first event")
        click("上一事件")
        require(at()==0,"previous event")
        p.get_by_label("播放倍速").select_option("60")
        click("播放")
        p.wait_for_function("()=>Number(document.querySelector('.slider input').value)>5")
        click("暂停")
        stamp=at()
        p.wait_for_timeout(110)
        require(at()==stamp and stamp>5,"playback stalled")
        p.locator(":focus").evaluate_all("els=>els.forEach(e=>e.blur())")
        p.keyboard.press("Space")
        expect(b("暂停")).to_be_visible()
        p.keyboard.press("Space")
        expect(b("播放")).to_be_visible()
        for name,key,view,filename in [
            ("开班","S001.1","inlet",None),("抓取码托","GRIP","packing","03_逐箱码托"),
            ("自动搬运","C1","follow","04_自动搬运"),("叉车进厢","F1","follow","05_叉车进厢"),
            ("末车驶离","T08","dock","06_末车驶离")]:
            click(name)
            expect(target()).to_have_value(key)
            expect(canvas()).to_have_attribute("data-view",view)
            require(float(canvas().get_attribute("data-at"))==at(),"canvas time mismatch")
            if name=="叉车进厢":
                seek(2150)
                expect(p.locator(".inspector .badge")).to_have_text("进厢")
            if filename:
                shot(filename)
        click("首趟交接")
        expect(p.locator(".transit-rows button")).to_have_count(8)
        click("看最终状态")
        require(at()==216432,"handover horizon")
        click("重新播放")
        expect(b("暂停")).to_be_visible()
        click("暂停")
        require(at()<216432,"play at end did not restart")
        click("仓内")
        seek(28800)
        expect(b("下一事件")).to_be_disabled()
        mark("Clock, start/end, event steps, speed, keyboard, shortcuts and cargo-in-truck seek")

        for code in SCENES:
            reference=change(code)
            raw=get_download("导出当前情景完整记录")
            actual=json.loads(raw)
            require(actual==reference,code+" export mismatch")
            source_rows=review[code]
            report["cases"][code]=dict(json_sha256=sha256(raw).hexdigest(),records_equal=True,
                signed=source_rows["states"].get("HANDED",0),pending=source_rows["undetermined"])
            if code=="HOLD":
                expect(p.locator(".inspector .badge")).to_have_text("已隔离")
                click("S003.2")
                expect(target()).to_have_value("S003.2")
                expect(p.locator(".inspector .badge")).to_have_text("已隔离")
            elif code=="MAINT":
                expect(p.locator(".inspector .badge")).to_have_text("检修中")
            elif code=="TRUCK":
                expect(p.locator(".inspector .badge")).to_have_text("车辆未到")
            elif code=="ARRIVE":
                expect(p.locator(".wait-grid strong").nth(1)).to_have_text("32分57秒")
                seek(4087)
                expect(p.locator(".wait-grid strong").nth(1)).to_have_text("35分14秒")
                seek(13942)
                expect(p.locator(".wait-grid strong").nth(2)).to_have_text("2时44分15秒")
            elif code=="SAFETY":
                expect(p.locator(".inspector .badge")).to_have_text("复核留车")
                shot("07_复核留车")
                target().select_option("T06")
                seek(28800)
                expect(p.locator(".wait-grid strong").nth(2)).to_have_text("4时51分35秒")
            elif code=="ROAD":
                expect(p.locator(".inspector .badge")).to_have_text("已过承诺")
                shot("08_运输延误")
            elif code=="AGE":
                seek(24)
                expect(p.locator(".metrics .alert")).to_have_count(0)
                seek(25)
                expect(p.locator(".metrics .alert")).to_contain_text("1 票")
                expect(p.locator(".warn-text")).to_contain_text("已超时")
            elif code=="BILL":
                expect(p.locator(".warn-text")).to_contain_text("3,002 元")
            click("看最终状态")
            expect(p.locator(".metrics strong").last).to_have_text(str(source_rows["states"]["HANDED"]))
            require(at()==reference['ends'],code+" end")
            if code=="SAFETY":
                expect(p.locator(".inspector .badge")).to_have_text("待处理")
                expect(p.locator(".wait-grid strong").nth(2)).to_have_text("4时51分35秒")
                expect(p.locator(".warn-text")).to_contain_text("截至")
            if code=="ROAD":
                expect(p.locator(".inspector .badge")).to_have_text("迟交")
                viewport(320,800,"ROAD")
                viewport(1440,900,"ROAD")
                click("回仓查看车次作业")
                expect(canvas()).to_have_attribute("data-view","follow")
                require(at()==2018,"return at prepare")
        mark("All nine downloaded records equal native results, status and cutoff examples")
        click("作业台账")
        expect(p.locator(".numbers")).to_contain_text("未达目标")
        expect(p.locator(".numbers")).to_contain_text("达到目标")
        rows=sheet("车次与等待",8)
        require(rows[1][-2:]==["300200","263000"] and rows[2][-2:]==["",""],"financial nulls")
        shot("09_双口径台账",True)
        viewport(320,820,"BILL ledger")
        change("NORMAL")
        viewport(1440,900,"ledger")
        click("逐票时效")
        rows=sheet("逐票时效",40)
        require(rows[1][:4]==["S001","T01","24","2875"],"warehouse clock")
        p.get_by_label("筛选记录").fill("no_match")
        expect(p.locator(".empty")).to_be_visible()
        click("清空筛选")
        expect(p.locator("tbody tr")).to_have_count(40)
        click("资源账")
        rows=sheet("资源账",866)
        require(sum(int(row[-1]) for row in rows[1:] if row[0] in ("P1","P2","P3"))==14507,"person-time")
        click("工序与等待")
        click("下一页")
        expect(p.locator(".pager")).to_contain_text("2 /")
        click("上一页")
        sheet("工序与等待",1442)
        p.get_by_label("筛选记录").fill("S001.1")
        require(p.locator("tbody tr").count()>1,"operation search")
        p.locator("tbody .entry").first.click()
        expect(target()).to_have_value("S001.1")
        require(at()==24,"operation-to-scene")
        mark("CSV exports, person-time, unknown fees, text search, pagination, event link")
        click("模型核验")
        click("重算并核对 9 个情景")
        expect(p.locator(".checks .section-title")).to_contain_text("9 / 9 一致")
        require(p.locator(".check-row .good").count()==9,"proof checks")
        uploader=p.get_by_label("载入原生记录")
        status=p.locator('[role="status"]')
        uploader.set_input_files(str(native/"NORMAL.json"))
        expect(status).to_contain_text("逐字段一致")
        shot("10_模型核验",True)
        uploader.set_input_files(str(native/"ROAD.json"))
        expect(status).to_contain_text("记录.id")
        def upload(data):
            uploader.set_input_files({"name":"probe.json","mimeType":"application/json","buffer":data})
        tampered=read(native/"NORMAL.json")
        tampered["trips"][0][9]=0
        upload(json.dumps(tampered,ensure_ascii=False).encode("utf-8"))
        expect(status).to_contain_text("记录.trips[0][9]")
        upload(b'{"broken":}')
        expect(status).to_contain_text("无法读取")
        upload(b' '*3145729)
        expect(status).to_contain_text("无法读取")
        viewport(320,810,"proof")
        viewport(1366,768,"proof")
        p.locator(".check-row").nth(5).click()
        expect(status).to_have_count(0)
        click("仿真现场")
        expect(target()).to_have_value("T04")
        expect(canvas()).to_have_attribute("data-mode","3d")
        mark("Browser computes all digests. Exact external record accepted, different case, edited money, broken JSON and oversized file rejected")

    def run_flat(browser):
        nonlocal p
        p=browser.new_page(viewport={"width":1280,"height":780},locale="zh-CN",
                           offline=True,reduced_motion="reduce")
        bind(p)
        expect(canvas()).to_have_attribute("data-mode","2d")
        expect(b("垂直俯视")).to_be_disabled()
        click("自动搬运")
        click("放大")
        require(zoom()>1 and at()==751,"plan view zoom or clock")
        click("复位机位")
        require(zoom()==1,"plan reset")
        shot("12_无三维加速")
        change("TRUCK")
        click("看最终状态")
        expect(p.locator(".metrics strong").last).to_have_text("34")
        click("返回仓内班末")
        require(at()==28799,"go to shift cutoff")
        expect(canvas()).to_have_attribute("data-mode","2d")
        mark("WebGL disabled, reduced motion, flat rendering, clock and transport return")

    try:
        with sync_playwright() as pw:
            for graphics,flags,fn in [("webgl2",RENDER_FLAGS,run_webgl),("plan",["--disable-webgl"],run_flat)]:
                browser=pw.chromium.launch(executable_path=str(binary),headless=True,args=flags)
                report["browser"][graphics]={"version":browser.version,"flags":flags}
                try:
                    fn(browser)
                except Exception:
                    if p is not None and not p.is_closed():
                        shot("失败时画面")
                    raise
                finally:
                    browser.close()
        require(not report['errors'] and not report["remote_requests"],str(report['errors']))
        report["status"]="PASS"
    except Exception as err:
        report["after"]=stage
        report["reason"]=str(err)[:500]
        raise
    finally:
        (folder/"浏览器核验.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return report


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("html",type=Path)
    cli.add_argument("acceptance",type=Path)
    cli.add_argument("out",type=Path)
    cli.add_argument("--browser",type=Path,default=CHROME)
    args=cli.parse_args()
    data=verify(args.html,args.acceptance,args.out,args.browser)
    print(data["status"],len(data["cases"]),"cases,",len(data["screenshots"]),"screenshots")
