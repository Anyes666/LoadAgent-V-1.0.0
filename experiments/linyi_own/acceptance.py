"""Check the actual archive in isolation. No calls to external services."""
import json
import subprocess
import sys

from playwright.sync_api import sync_playwright,expect
from experiments.linyi_modes.acceptance import extract
from .archive import Run,check,read,digest,dump,parent,walk
from .delivery import ZIP,NAME
from .preview import runtime
from .quality import files,links
from .verify_delivery import inventory


def offline(path):
    errors=[]
    requests=[]
    views=[]
    with sync_playwright() as engine:
        browser=engine.chromium.launch(executable_path=runtime.CHROME,headless=True)
        try:
            page=browser.new_page(offline=True,viewport={"width":1440,"height":980})
            page.set_default_timeout(18000)
            page.on("request",lambda req:requests.append(req.url.split(":",1)[0]))
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(path.as_uri(),wait_until="load")
            expect(page.get_by_test_id("gain")).to_have_text("-737.64")
            expect(page.get_by_test_id("balance")).to_have_text("145,353.96")
            expect(page.get_by_test_id("mixed")).to_have_text("5 / 41,334")
            for w in (1440,390):
                page.set_viewport_size({"width":w,"height":980})
                for i in range(5):
                    page.locator("nav button").nth(i).click()
                    if i==4:
                        page.wait_for_selector(".tickets")
                    check(page.evaluate("document.documentElement.scrollWidth")<=w,"extracted layout")
                    views.append([w,i])
                page.locator("nav button").first.click()
            page.get_by_label("基础货机会",exact=True).select_option("ROOM")
            expect(page.get_by_test_id("gain")).to_have_text("+46.16")
            version=browser.version
        finally:
            browser.close()
    check(requests==["file"] and not errors,"network or page error")
    return dict(version=version,views=views,errors=0,protocols=requests,weeklyFen=-73764,onceFen=4616)


def reject_mutants(home):
    # Perform negative checks in memory without changing the extracted files.
    from .verify_cash import verify_case
    rate=read(home/"receipts/rate.json")
    case=read(home/"receipts/1/summary.json")["cases"]["ROOM"]
    data=[read(home/"data/1"/folder/"ROOM.json") for folder in ("tickets","carrier","own")]
    check(verify_case(case,*data,rate,1)["ok"],"negative control reference")
    saved=case["finance"]["profit"]
    case["finance"]["profit"]=saved+1
    try:
        verify_case(case,*data,rate,1)
    except (AssertionError,ValueError):
        pass
    else:
        raise ValueError("one-cent perturbation missed")
    case["finance"]["profit"]=saved
    from .verify_delivery import native
    from .sweep import audit
    model,results,_,_=native(home,"1")
    arm=next(v for v in model["scenarios"] if v["id"]=="ROOM")
    log=results["ROOM"]
    check(audit(model,arm,log)["operations"]>0,"resource reference")
    log["events"][0][0]+=1
    try:
        audit(model,arm,log)
    except ValueError:
        return dict(profitCent="REJECTED",readySecond="REJECTED")
    raise ValueError("one-second perturbation missed")


def run(package):
    with Run("acceptance","acceptance "+package,files(),package=package) as r:
        info=read(r.get(package,"package.json","package"))
        path=r.private_file(package,ZIP,"package")
        m=parent(package)[2]
        check(digest(path)==info["sha256"] and info["zipBytes"]==path.stat().st_size,"archive digest")
        expected={key[3:]:h for key,h in m["private_hashes"].items() if key.startswith("交付/")}
        check(expected["sha256.json"]==info["index"] and len(expected)==info["files"],"archive identity")
        here=r.private/"x"
        r.note("Unpacking physical copy and checking member digests")
        num=extract(path,here,expected)
        check(inventory(here)==num-1,"offline inventory")
        q=read(here/"receipts/quality.json")
        check(links(here)==q["links"],"portable links")
        report=read(here/"receipts/study/evidence_manifest.json")
        for row in report["files"]:
            check(digest(here/"receipts/study"/row["path"])==row["sha256"],"study hash")
        args=[sys.executable,"-B","-I","-S","-X","utf8","verify_delivery.py"]
        r.note("Detached Python, standard library only, replaying the sealed evidence")
        log=r.private/"verify.log"
        with log.open("xb") as output:
            subprocess.run(args,cwd=here,stdout=output,stderr=subprocess.STDOUT,check=True,timeout=600)
        result=json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
        check(result==dict(technical="PASS",business="NO_GO",production=False,optimization=False,
            cases=36,orderChecks=622017,carrierChecks=168556,truckChecks=38,totalJobs=3592308,pairs=24,tables=14),
            "replay outcome")
        r.note("Checking adverse controls and extracted HTML")
        bad=reject_mutants(here)
        site=offline(here/NAME)
        check(walk(here)==expected,"unpacked files changed")
        receipt=dict(**result,archive=info["sha256"],index=info["index"],files=num,bytes=info["bytes"],
             zipBytes=info["zipBytes"],version=info["version"],quality=info["quality"],package=package,
             tests=q["passed"],subtests=q["subtests"],site=site,adverse=bad,
             independentData=False,holdout=False,dispatch=False,command="python "+" ".join(args[1:]))
        dump(r.out/"acceptance.json",receipt)
        r.note("Technical PASS / business NO_GO, offline evidence accepted")


if __name__=="__main__":
    run(sys.argv[1])
