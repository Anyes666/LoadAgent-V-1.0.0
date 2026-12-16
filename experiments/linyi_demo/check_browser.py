"""Exercise only the standalone synthetic teaching file in an offline Chromium context."""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import mkdtemp
from playwright.sync_api import expect, sync_playwright


HERE = Path(__file__).resolve().parent
HTML = HERE / "offline/设备交接三维联调.html"


def check(condition, label):
    if not condition:
        raise ValueError(label)


def exercise(browser, folder):
    references = json.loads((HERE / "audit.json").read_text("utf8"))["digests"]
    report = dict(browser=browser.version, sha256=hashlib.sha256(HTML.read_bytes()).hexdigest(),
                  layouts=[], exports={}, cues=[], docks=[], contacts=[])
    page = browser.new_page(offline=True, accept_downloads=True, reduced_motion="reduce",
                            viewport={"width":1440, "height":930}, locale="zh-CN")
    errors = []
    requests = []
    page.on("pageerror", lambda e: errors.append(str(e)[:160]))
    page.on("console", lambda e: errors.append(e.text[:160]) if e.type=="error" else None)
    page.on("request", lambda r: requests.append(r.url.partition(":")[0]))
    page.set_default_timeout(12500)
    page.goto(HTML.as_uri())
    canvas = page.locator("canvas.model-canvas")
    slider = page.locator(".slider input")
    choice = page.get_by_label("选择作业片段", exact=True)

    def ready():
        expect(page.locator(".verified")).to_have_text("与历史账本一致", timeout=22000)

    def click(name):
        page.get_by_role("button", name=name, exact=True).first.click()

    def seek(t):
        slider.evaluate("""(el,t)=>{
          Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,String(t));
          el.dispatchEvent(new Event('input',{bubbles:true}))
        }""", t)
        page.wait_for_function("t=>Math.abs(+document.querySelector('.model-canvas').dataset.at-t)<.012", arg=t)

    def piece(label):
        return canvas.evaluate("(c,k)=>c.readComponents([k])", label)

    def shot(name):
        page.mouse.move(0,0)
        page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        page.screenshot(path=folder/(name+".png"), animations="disabled")

    ready()
    expect(canvas).to_have_attribute("data-mode","3d")
    check(piece("G2") and piece("S006.1"),"default gantry load")
    shot("gantry")
    options = choice.locator("option").evaluate_all("a=>a.map(o=>o.value).filter(Boolean)")
    check(len(set(options))==len(options)==21,"cue count")
    for cue in options:
        choice.select_option(cue)
        expect(page.locator(".motion-title")).to_be_visible()
        a,b = (float(slider.get_attribute(k)) for k in ("min","max"))
        check(b>a>=0, "cue interval")
        for stamp in ((a+b)/2,b,a):
            seek(round(stamp,2))
        check(page.locator(".phase-list button").count()>0, "phases")
        report["cues"].append(cue)
    choice.select_option("bridge")
    click("叉孔特写")
    for second, mm in ((2278,14),(2280.3,0),(2286.5,199)):
        seek(second)
        expect(page.locator(".scene")).to_contain_text(f"{mm} mm")
        check(piece("G2L") and piece("G2R") and piece("C2base") and piece("S006.1"),"handoff bodies")
        report["contacts"].append([second,mm])
    shot("contact")
    choice.select_option("print")
    seek(554.5)
    label = piece("tagS001.1")[0]["origin"]
    seek(557.5)
    check(piece("tagS001.1")[0]["origin"]==label and abs(piece("LABEL")[0]["origin"][1]-label[1])>250,
          "label release")
    for event, steps in (("door",[(3515,530,0),(3517.5,265,0),(3520,0,0),(3548,0,240),(3552,0,480)]),
                         ("check",[(4375,0,480),(4379,0,240),(4383,0,0),(4399.5,265,0),(4402,530,0)])):
        choice.select_option(event)
        click("月台剖视")
        for t,gap,reach in steps:
            seek(t)
            expected = [str(gap)+" mm",str(reach)+" mm"]
            expect(page.locator(".dock-inset b").last).to_have_text(expected[-1])
            check(page.locator(".dock-inset b").all_text_contents()[-2:]==expected,"dock readout")
            z = piece("N7.LOCK")[0]["origin"][2]
            lip = piece("N7.LIP")[0]["origin"][1]
            check(abs(z+520+gap)<.01 and abs(lip+reach)<.01,"lock and bridge")
            report["docks"].append([t,gap,reach])
            if t==3548:
                shot("bridge")
        click("回到工位")
    choice.select_option("fork")
    seek(3690)
    check(piece("T02") and not piece("T02.SHELL"),"truck cross section")
    shot("loading")
    click("仓内")
    click("全仓")
    seek(8350)
    shot("overview")
    for code,h in references.items():
        page.get_by_label("选择情景", exact=True).select_option(code)
        ready()
        with page.expect_download() as dl:
            click("导出当前情景完整记录")
        raw = Path(dl.value.path()).read_bytes()
        check(hashlib.sha256(raw).hexdigest()==h, "ledger "+code)
        report["exports"][code]=h
    click("模型核验")
    click("重算并核对 9 个情景")
    expect(page.locator(".check-row .good")).to_have_count(9, timeout=30000)
    for section in ("模型核验","仿真现场"):
        if section=="仿真现场":
            click(section)
        for w,h in ((1440,930),(1024,820),(390,870)):
            page.set_viewport_size(dict(width=w,height=h))
            page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
            check(page.evaluate("document.documentElement.scrollWidth<=innerWidth"), "layout "+section+str(w))
            report["layouts"].append([section,w,h])
    check(not errors and set(requests)=={"file"} and len(report["exports"])==9, "offline page "+str(errors[:2]))
    return dict(**report, requests=requests, errors=errors, checked=True, realRelease=False)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("--chrome",type=Path,help="Optional path to a local Chromium browser")
    cli.add_argument("--output",type=Path,default=HERE.parents[1]/"exports/linyi_demo")
    args=cli.parse_args()
    args.output.mkdir(exist_ok=True,parents=True)
    folder=Path(mkdtemp(dir=args.output,prefix="browser-"))
    print(folder,flush=True)
    with sync_playwright() as p:
        b=p.chromium.launch(executable_path=args.chrome,headless=True)
        try:
            result=exercise(b,folder)
        finally:
            b.close()
    (folder/"browser.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print("PASS",len(result["cues"]),"cues",len(result["exports"]),"scenarios")


if __name__=="__main__":
    main()
