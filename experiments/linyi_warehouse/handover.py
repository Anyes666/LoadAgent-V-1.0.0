"""Offline delivery under the enterprise root. Only the receipt is stored in the workbench."""
import csv
import re
from playwright.sync_api import sync_playwright,expect
from experiments.linyi_automation.browser_check import CHROME, RENDER_FLAGS
from .batch import Trial, HERE, check, read, dump, digest, walk
from .records import copy_checked, REFERENCE, SELECTION
from .extract import detailed,screens
from . import ple

APP="临沂整仓仿真.html"
TRAINING="设备交接三维联调.html"


def offline_check(t,folder,packet):
    errors=[]
    messages=[]
    with sync_playwright() as engine:
        browser=engine.chromium.launch(executable_path=str(CHROME),headless=True,args=RENDER_FLAGS)
        t.m["environment"]["browser"]=browser.version
        context=browser.new_context(viewport={"width":1480,"height":940},offline=True,reduced_motion="reduce")
        context.on("request",lambda r:errors.append("network") if r.url.startswith(("http:","https:","ws:","wss:")) else None)
        def watch(p):
            p.set_default_timeout(20000)
            p.on("pageerror",lambda e:errors.append(str(e)[:300]))
            p.on("console",lambda m:messages.append(m.text[:300]) if m.type in ("warning","error") else None)
        context.on("page",watch)
        page=context.new_page()
        page.goto((folder/APP).as_uri())
        expect(page.locator("html")).to_have_attribute("data-verified",packet)
        expect(page.locator("h1")).to_have_text("设备作业回放")
        with page.expect_popup() as link:
            page.locator(".toolstrip a").click()
        other=link.value
        expect(other.locator(".verified")).to_have_text("账本与 AnyLogic 一致")
        check(other.url==(folder/TRAINING).as_uri(),"missing companion")
        other.close()
        for k in (0,2):
            page.locator(".kindbar button").nth(k).click()
            page.locator(".port-open").first.click()
            page.locator(".port-cams button").last.click()
            page.locator(".contact-steps button").nth(3).click()
            expect(page.locator(".port-canvas")).to_have_attribute("data-owner","装车机货叉" if k==0 else "同步升降滑靴")
            canvas=page.locator(".port canvas")
            check(canvas.evaluate("c=>c.getContext('webgl2')?.isContextLost()===false"),"missing 3D")
            page.wait_for_timeout(200)
            page.screenshot(path=str(t.private/("检查底架"+str(k)+".png")))
            page.keyboard.press("Escape")
        page.locator("nav button").nth(1).click()
        page.get_by_text("72 h",exact=True).first.click()
        expect(page.get_by_test_id("left")).to_contain_text("200")
        expect(page.get_by_test_id("at-risk")).to_contain_text("1,227")
        page.locator("nav button").nth(4).click()
        expect(page.locator("table.compare tbody tr")).to_have_count(6)
        page.goto((folder/"研究报告.html").as_uri())
        check(page.locator("main img").evaluate_all("els=>els.length===27 && els.every(e=>e.complete&&e.naturalWidth>0)"),
              "portable report figures")
        page.close()
        browser.close()
    dump(t.private/"runtime_checks.json",dict(errors=errors,messages=messages))
    check(not errors and not messages,"browser review")
    return dict(entry=True,companion=True,contextChecks=2,cut72=True,sixCases=True,
                reportImages=27,warnings=0,errors=0,remoteRequests=0)


def package(t,refs):
    dest=t.private/"交付"
    dest.mkdir()
    models=dest/"AnyLogic"
    ledgers=dest/"核算明细"
    report=REFERENCE/"report/研究报告.html"
    t.m["stage"]="frozen references and copied models"
    _,inside,off=t.upstream(refs["offline"],["app/"+APP,"app/"+TRAINING,"build.json"])
    main,_,main_m=t.upstream(refs["native"],["LinyiAutomatedHub.alp"])
    native_dir,work,world=t.upstream(refs["whole"],["model/LinyiWarehouseDES.alp","engine.json"])
    _,base,p0=t.upstream(refs["prepared"],["payload.json","fixture_profiles.json"])
    verified,final,v=t.upstream(refs["verified"],["accounting.json","verification.json"])
    _,stage,x=t.upstream(refs["exposure"],["position_terms.json"])
    _,terms,record=t.upstream(refs["bounds"],["deadline_terms.json","bounds.json"])
    _,rows,lm=t.upstream(refs["lineage"],["企业记录与派生字段.csv","lineage.json"])
    source=read(base/"payload.json")
    cases=[u["id"] for u in source["scenarios"]]
    exports=["csv/"+sid+name+".csv" for name in ("运单","车次") for sid in cases]
    log,session,review=t.upstream(refs["browser"],["browser.json","motion.json","csv/六情景.csv",*exports])
    audit=read(log/"browser.json")
    check(audit["status"]=="PASS" and not audit["errors"] and not audit["warnings"] and
          audit["offline"]==off["run_id"] and audit["native"]["run"]==world["run_id"] and
          world["parent_run"]==p0["run_id"] and audit["native"]["verify"]==v["run_id"] and
          x["native_parent"]==world["run_id"] and x["validation"]==v["run_id"],"parent chain")
    check(read(REFERENCE/"inputs/release_inputs.json")==refs,"selection differs from report")
    check(read(log/"motion.json")["source"]==audit["payload"],"changed playback")
    for model in [APP,TRAINING]:
        copy_checked(inside/"app"/model,dest/model,off["private_hashes"]["app/"+model])
    check(digest(dest/APP)==audit["html"],"app hash")
    copy_checked(main/"LinyiAutomatedHub.alp",models/"LinyiAutomatedHub.alp",main_m["outputs"]["LinyiAutomatedHub.alp"])
    path=copy_checked(work/world["model"],models/"LinyiWarehouseDES.alp",world["model_sha256"])
    h,ids=ple._embedded(path)
    check(h==world["embedded_sha256"] and ids==cases,"embedded input")
    for p in ("complete.txt","engine.json","clock.json","result.json"):
        rel=world["native"]+"/"+p
        t.pin("receipt_"+p,work/rel,world["private_hashes"][rel])
    ple._verify(work/world["native"],h,ids)
    check(digest(work/world["native"]/"result.json")==audit["native"]["result"],"whole clock and UI differ")
    actual=read(work/world["native"]/"result.json")
    book=read(final/"accounting.json")
    access=read(stage/"position_terms.json")
    deadlines=read(terms/"deadline_terms.json")
    status=read(verified/"verification.json")["scenarios"]
    check(all(v["status"]=="PASS" for v in status.values()),"unverified scenario")
    copy_checked(t.pin("reader",report,read(REFERENCE/"logs/reader.json")["sha256"][1],"offline paper"),dest/"研究报告.html")
    copy_checked(HERE/"使用说明.md",dest/"使用说明.md")
    copy_checked(session/"csv/六情景.csv",ledgers/"六情景.csv")
    copy_checked(rows/"企业记录与派生字段.csv",ledgers/"企业记录与派生字段.csv")
    reviews=screens(ledgers,read(base/"fixture_profiles.json"),{u["id"]:u for u in source["tickets"]})
    check(reviews==783,"missing profile")
    counts={}
    for sid in cases:
        t.m["stage"]="file readback "+sid
        area=ledgers/sid
        counts[sid]=detailed(area,source,actual[sid],book[sid],access[sid]["access"],deadlines[sid])
        for name,metric in (("运单","orders"),("车次","trips")):
            target=copy_checked(session/"csv"/(sid+name+".csv"),area/(name+".csv"))
            with target.open(encoding="utf-8-sig",newline="") as f:
                header,*values=csv.reader(f)
            check(len(values)==len(book[sid][metric]) and {q[1] for q in values}==set(book[sid][metric]) and
                all(len(q)==len(header) for q in values),"keys after distribution")
            counts[sid][name]=len(values)
    for rel in re.findall(r"\]\(([^)]+)\)", (dest/"使用说明.md").read_text(encoding="utf8")):
        check((dest/rel).is_file() and (dest/rel).resolve().is_relative_to(dest.resolve()),"guide link")
    t.m["stage"]="check actual local entry"
    receipt=offline_check(t,dest,audit["payload"])
    before=walk(dest)
    check(len(before)==69,"unexpected delivery size")
    dump(dest/"校验清单.json",dict(version="LY-WH-1.0",controlled=True,dispatch=False,
          parents=refs,filesBeforeManifest=before,checks=receipt))
    check(all(digest(dest/k)==h for k,h in before.items()),"readback after writing")
    t.m.update(native_parent=world["run_id"],offline=off["run_id"],browser_check=review["run_id"])
    dump(t.out/"receipt.json",dict(count=len(before)+1,checked=counts,profiles=reviews,
         rawTickets=len(source["tickets"]),app=audit["html"],payload=audit["payload"],nativeResult=audit["native"]["result"],
         portableReport=digest(report),manifest=digest(dest/"校验清单.json"),browser=receipt,optimization=False,
         model=digest(path),embedded=h,whole=refs["whole"],lineage=lm["run_id"],bounds=record["run_id"]))
    print("verified",len(before)+1,"delivery files",flush=True)


if __name__=="__main__":
    refs=read(SELECTION)
    files=[SELECTION]+[HERE/k for k in ("extract.py","handover.py","ple.py","records.py","reader.py","reader.css",
            "reader_check.py","figures.py","使用说明.md","README.md")]
    with Trial("handover","handover",dict(refs=refs,controlled=True),files) as task:
        package(task,refs)
