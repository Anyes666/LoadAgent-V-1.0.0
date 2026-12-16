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
RENDER_FLAGS = ["--enable-gpu","--use-angle=d3d11","--ignore-gpu-blocklist","--disable-dev-shm-usage"]
SOFTWARE = ["--use-angle=swiftshader","--enable-unsafe-swiftshader"]
SCENES = ("NORMAL","MAINT","HOLD","TRUCK","ARRIVE","SAFETY","ROAD","AGE","BILL")


def verify(file, acceptance, folder, binary, *, quick=False):
    folder.mkdir(parents=True, exist_ok=False)
    run = read(acceptance / "原生运行选择.json")["Audit"]
    source = ROOT / "artifacts/linyi_automation" / run
    meta = read(source / "manifest.json")
    native = source / meta["native"]
    config = read(native/"parameters.json")
    normal = read(native/"NORMAL.json")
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
        expect(page.locator(".verified")).to_have_text("账本与 AnyLogic 一致",timeout=20000)

    def shot(name, full=False):
        path = screen / (name+".png")
        p.screenshot(path=str(path), full_page=full, animations="disabled")
        report["screenshots"][path.name] = digest(path)

    def b(name):
        return p.get_by_role("button",name=name,exact=True).first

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
        p.wait_for_function("t=>Math.abs(+document.querySelector('.slider input').value-t)<.012",arg=stamp)
        if canvas().count():
            p.wait_for_function("t=>Math.abs(+document.querySelector('.model-canvas').dataset.at-t)<.012",arg=stamp)

    def change(code):
        p.get_by_label('选择情景',exact=True).select_option(code)
        expected=read(native / (code+".json"))
        expect(p.locator(".verified")).to_have_text("账本与 AnyLogic 一致")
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

    def clip(code):
        p.get_by_label("选择作业片段",exact=True).select_option(code)
        expect(p.get_by_label("选择作业片段",exact=True)).to_have_value(code)
        expect(p.locator('.motion-title')).to_be_visible()
        expect(b('片段')).to_have_attribute("aria-pressed","true")

    def present(k):
        return canvas().evaluate("(c,k)=>c.readComponents([k])",k)

    def run_webgl(browser):
        nonlocal p
        p=browser.new_page(viewport={"width":1460,"height":940}, locale="zh-CN",accept_downloads=True,
                           offline=True,reduced_motion="reduce")
        bind(p)
        mark("01 direct offline file, WebGL and selected pallet")
        c=canvas()
        expect(c).to_have_attribute("data-mode","3d")
        report["browser"]["gpu_info"]=c.evaluate("""c=>{
          const gl=c.getContext('webgl2'), ext=gl.getExtension('WEBGL_debug_renderer_info')
          return ext?gl.getParameter(ext.UNMASKED_RENDERER_WEBGL):gl.getParameter(gl.RENDERER)
        }""")
        require(abs(at()-2286.5)<.02 and present('S006.1') and present('G2'),'default pose')
        shot("01_龙门带载")
        for k in ("场内标牌","搬运通道"):
            before=b(k).get_attribute('aria-pressed')
            click(k)
            expect(b(k)).not_to_have_attribute('aria-pressed',before)
            click(k)
        click('放大场景')
        expect(b('退出大图')).to_be_visible()
        p.keyboard.press('Escape')
        expect(b('放大场景')).to_be_visible()
        z=zoom()
        click('放大')
        require(zoom()>z,'plus')
        click('缩小')
        require(abs(zoom()-z)<.01,'minus')
        box=c.bounding_box()
        p.mouse.move(box["x"]+box["width"]*.52,box["y"]+box["height"]*.5)
        radius=float(c.get_attribute("data-radius"))
        bearing=float(c.get_attribute("data-azimuth"))
        p.mouse.wheel(0,-118)
        p.wait_for_function("(r)=>+document.querySelector('.model-canvas').dataset.radius<r",arg=radius)
        p.mouse.move(box["x"]+box["width"]*.31,box["y"]+box["height"]*.75)
        p.mouse.down()
        p.mouse.move(box["x"]+box["width"]*.42,box["y"]+box["height"]*.62,steps=6)
        p.mouse.up()
        require(abs(float(c.get_attribute("data-azimuth"))-bearing)>.02,'drag bearing')
        click('垂直俯视')
        expect(b('垂直俯视')).to_have_attribute('aria-pressed','true')
        click('垂直俯视')
        click('回到片段起点')
        require(at()==2264,"wrong reset")
        click('下一事件')
        require(at()>2264,"next event")
        click('上一事件')
        require(at()==2264,"previous event")
        click("播放")
        p.wait_for_function("()=>+document.querySelector('.slider input').value>2264.14")
        click('暂停')
        a=at()
        p.wait_for_timeout(180)
        require(abs(a-at())<.02,"pause")

        mark("02 enter all 21 operations with IDs and safe seek boundaries")
        chooser=p.get_by_label('选择作业片段',exact=True)
        opts=[(o.get_attribute("value"),o.inner_text()) for o in chooser.locator("option").all() if o.get_attribute('value')]
        require(len(opts)==len(set(k for k,_ in opts))==21,"cue list")
        report['clips']={}
        for i,(k,title) in enumerate(opts):
            clip(k)
            s=p.get_by_role('slider')
            start,end=(float(s.get_attribute(n)) for n in ("min","max"))
            require(end>start>=0,k+" bad duration")
            v={'cart':.53,'bridge':.56,'grip':.06,'measure':.4,'entry':.55,'seal':.56,
               'print':.49,'fork':.44,'pad':.69,'empty':.36,'landing':.57}.get(k,.44)
            stamp=round(start+(end-start)*v,2)
            seek(stamp)
            require(int(c.get_attribute('data-objects'))>=1,'no visible equipment '+k)
            require(p.locator(".phase-list button").count()>0,k+" steps")
            report["clips"][k]=dict(start=start,stop=end,example=stamp,caption=title)
            shot(f"{i+2:02d}_"+title.split("·")[0].strip()[2:].strip())
            seek(end)
            seek(start)
        mark("03 slot take-up, held contact, deck departure and fork release")
        clip("bridge")
        click("叉孔特写")
        expect(c).to_have_attribute("data-view","tines")
        for t,k,phrase in [(2278,"23_进叉","14 mm"),(2280.3,"24_承托","0 mm"),(2286.5,"25_抬升","199 mm")]:
            seek(t)
            expect(p.locator('.motion-values')).to_contain_text('199 mm')
            expect(p.locator('.scene')).to_contain_text(phrase)
            shot(k)
        seek(2285)
        require(present("G2L") and present("G2R") and present("C2base"),"missing handoff participants")
        clip('wrap')
        turns=[]
        for t,progress in ((499,0),(512,.25),(525,.5),(551,1),(558,1)):
            seek(t)
            actual=c.evaluate("c=>c.readFilm('S001.1')")
            require(actual and actual['total']>0 and abs(actual['n']/actual['total']-progress)<.01, 'film take-up')
            if progress:
                require(actual['bottom']==119 and 353<actual['top']<=990, 'film blocks the pocket or exceeds the carton')
                if progress>=.5:
                    require(actual['top']==990, 'film not over top course')
            turns.append(dict(second=t,**actual))
        report['ribbon']=turns
        # Reloading a cue must erase future material at source.
        seek(499)
        require(c.evaluate("c=>c.readFilm('S001.1').n")==0,'film survives rewind')
        clip("seal")
        require(p.locator('.phase-list button').count()==4,'nip steps')
        for t in (551,551.7,552.22,553):
            seek(t)
            require(bool(present('WEB'))==(t<553) and bool(present('NIP')),'film tail')
            if t==551.7:
                expect(p.locator('.motion-values dd').first).to_have_text("0 mm")
                shot('26_合夹断膜')
        clip('print')
        seek(554.5)
        shot('27_标签压贴')
        pos=present('tagS001.1')[0]['origin']
        seek(557.5)
        require(pos==present('tagS001.1')[0]['origin'] and
                abs(present('LABEL')[0]['origin'][1]-pos[1])>250,'label stick and retreat')
        report['joint']=[]
        for which,steps in [
            ('door',[(3515,530,0),(3517.5,265,0),(3520,0,0),(3548,0,240),(3552,0,480)]),
            ('check',[(4375,0,480),(4379,0,240),(4383,0,0),(4399.5,265,0),(4402,530,0)])]:
            clip(which)
            click('月台剖视')
            expect(c).to_have_attribute('data-view','joint')
            for t,gap,reach in steps:
                seek(t)
                measured=p.locator('.dock-inset b').all_text_contents()
                require(measured[-2:]==[str(gap)+' mm',str(reach)+' mm'],str(measured))
                z=present('N7.LOCK')[0]['origin'][2]
                lip=present('N7.LIP')[0]['origin'][1]
                require(abs(-520-z-gap)<.01 and abs(lip+reach)<.01,'restraint cross-section')
                report['joint'].append(dict(second=t,remaining=gap,extension=reach,dog_z=z,lip_y=lip))
                if t in (3517.5,3548,4399.5):
                    shot({3517.5:'月台_上升锁车',3548:'月台_伸桥',4399.5:'月台_下降解锁'}[t])
            click('回到工位')
            expect(c).to_have_attribute('data-view','dock')
        clip("fork")
        seek(3690)
        require(present('T02') and not present('T02.SHELL'),'open truck section')
        click('货厢剖视')
        require(present('T02.SHELL'),'show truck exterior')
        click('货厢剖视')
        require(not present('T02.SHELL'),'restore section')
        for sec,n in [(3655,'28_插叉'),(3673,'29_叉车侧移'),(3689,'30_叉装进厢'),(3707,'31_退叉'),(3722,'32_返回')]:
            seek(sec)
            shot(n)
        clip('exit')
        seek(4444.8)
        require(present('S006.1') and present('T02') and present('T02.SHELL'),'truck carries cargo to gate')
        seek(4445)
        require(not present('S006.1') and not present('T02'),'dispatch boundary')
        mark('04 select another pallet in place, full-pallet bypass, isolation and replay')
        clip('fork')
        seek(3690)
        click("仓内")
        target().select_option("S007.1")
        expect(c).to_have_attribute('data-view','follow')
        require(at()==3690,'selection reset time')
        clip('bridge')
        require('S007.1' in chooser.locator("option:checked").inner_text(),'wrong lot on replay')
        click("仓内")
        target().select_option("S002.1")
        require(chooser.locator('option[value="grip"]').count()==0 and chooser.locator('option[value="bridge"]').count()==1,'pre-palletised bypass')
        click("查看全仓示例")
        change('HOLD')
        require(chooser.locator('optgroup > option').count()==0,'did not isolate ticket')
        shot("33_整票隔离")
        change('NORMAL')
        click("仓内")
        click("全仓")
        seek(8350)
        shot("34_全仓")
        for label in ('量检','组托','顶升','龙门','装车','门岗'):
            click(label)
            expect(b(label)).to_have_attribute('aria-pressed','true')
        shot("35_场外核验区")

        mark("05 nine case downloads, event and resource ledgers")
        for code in SCENES:
            expected=change(code)
            raw=get_download("导出当前情景完整记录")
            require(raw==(native/(code+'.json')).read_bytes(), "export differs "+code)
            report["cases"][code]=dict(json_sha256=sha256(raw).hexdigest(),bytes=len(raw))
            if code in ("MAINT","TRUCK","SAFETY","ROAD","AGE","BILL"):shot("36_"+code)
            if code=="SAFETY":
                require(present("N7.FAULT") and present('N7.LOCK'),'failed secure interlock')
        change('NORMAL')
        click("全程")
        seek(187200)
        expect(p.locator('.transit')).to_contain_text("运输与交接")
        seek(normal['ends'])
        shot("37_末票交接")
        click('仓内')
        click('作业台账')
        rows=sheet("车次与等待",len(normal['trips']))
        require([int(v[6]) for v in rows[1:]]==[v[4] for v in normal['trips']],"CSV departures")
        shot("38_车次与等待",True)
        click("逐票时效")
        sheet("逐票时效",len(normal["tickets"]))
        p.get_by_label("筛选记录").fill("S006")
        require(p.locator("tbody tr").count()==1,"ticket filter")
        click("资源账")
        sheet("资源账",len(normal["holds"]))
        click("工序与等待")
        sheet("工序与等待",len(normal["ops"])+len(normal["waits"]))
        p.get_by_label("筛选记录").fill("S006.1")
        n=p.locator("tbody tr").count()
        require(1<n<=40,"operation filter")
        shot("39_工序与等待")
        p.locator("tbody button.entry").first.click()
        expect(canvas()).to_be_visible()
        click("模型核验")
        click("重算并核对 9 个情景")
        expect(p.locator(".check-row .good")).to_have_count(9)
        uploader=p.get_by_label("载入原生记录")
        status=p.locator('[role="status"]')
        def upload(data,expectation):
            uploader.set_input_files({"name":"test.json","mimeType":"application/json","buffer":data})
            expect(status).to_contain_text(expectation)
        upload(b'{"oops"', "无法读取")
        changed=read(native/"NORMAL.json")
        changed["legs"][1][3]+=1
        upload(json.dumps(changed,ensure_ascii=False).encode('utf8'),"legs[1][3]")
        shot("40_负例定位")
        upload((native/'NORMAL.json').read_bytes(),"逐字段一致")
        shot("41_核对成功",True)
        mark("06 desktop and narrow screen presentation")
        for w,h in [(1280,772),(390,844)]:
            viewport(w,h,"checks")
        click("仿真现场")
        change("MAINT");change("NORMAL")
        for w,h in [(390,844),(804,930),(1280,720),(1600,930)]:
            viewport(w,h,"scene")
            shot('42_'+str(w),w<900)
        click('仓内')
        click('全仓')
        if not quick:
            mark("07 inspect rendered matrices against the PLE observations")
            p.set_viewport_size({"width":1140,"height":786})
            params={k:read(native/((k if k!='contacts' else 'contact')+'.json')) for k in
                    ("contacts","actuators","supports","magazines","finishing")}
            params.update(geometry=config["geom"],trips=config["trips"])
            result=p.evaluate((Path(__file__).parent/"mesh_checks.js").read_text("utf8"),params)
            require(result["material_device_pairs"]*5==len(params["contacts"])
                    and result["distinct_gantry_pallets"]==len(config["lots"])
                    and result["finishing"]==len(params["finishing"])
                    and result["magazine_pallets"]==sum(len(r[4]) for r in params["magazines"])
                    and result["jack_parts"]==sum(1 for r in params["supports"] for d in r[3] if d[1])
                    and result["max_mm"]<.02 and result["max_rad"]<1e-5,"incomplete matrix check")
            report["matrices"]=result
        p.close()

    def run_software(browser):
        nonlocal p
        p=browser.new_page(viewport={"width":1300,"height":810},locale="zh-CN",offline=True,reduced_motion="no-preference")
        bind(p)
        mark("08 software WebGL and normal autoplay")
        expect(canvas()).to_have_attribute("data-mode","3d")
        p.wait_for_function("()=>+document.querySelector('.slider input').value>2264.05",timeout=30000)
        click("暂停")
        seek(2286.5)
        require(present('G2L') and present('S006.1'),'software graphics unavailable')
        shot('43_软件图形')
        p.close()

    def run_flat(browser):
        nonlocal p
        p=browser.new_page(viewport={"width":1260,"height":800},locale="zh-CN",offline=True,reduced_motion="reduce")
        bind(p)
        mark("09 planar backup with WebGL disabled")
        expect(canvas()).to_have_attribute("data-mode","2d")
        expect(p.locator(".scene")).to_contain_text("平面模式")
        seek(2281)
        click("放大")
        require(zoom()>1,"2D zoom")
        shot('44_平面备份')
        click("仓内")
        change("SAFETY")
        click("全程")
        change("ROAD")
        expect(p.locator(".transit")).to_be_visible()
        p.close()

    try:
        with sync_playwright() as pw:
            for graphics,flags,fn in [("webgl2",RENDER_FLAGS,run_webgl),("software",SOFTWARE,run_software),("plan",["--disable-webgl"],run_flat)]:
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
        report["status"]="PREVIEW" if quick else "PASS"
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
    cli.add_argument("--quick",action="store_true",help="Preview only. Skips rendered-matrix sweep.")
    args=cli.parse_args()
    data=verify(args.html,args.acceptance,args.out,args.browser,quick=args.quick)
    print(data["status"],len(data["cases"]),"cases,",len(data["screenshots"]),"screenshots")
