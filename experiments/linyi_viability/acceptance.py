"""Independent archive extraction, rejection tests and offline browser check."""
from copy import deepcopy
import json
import sys
import subprocess
from experiments.linyi_modes.acceptance import extract
from experiments.linyi_own.sweep import audit
from .archive import Run,check,read,digest,dump,parent,walk
from .delivery import ZIP,NAME,files,links
from .verify_delivery import inventory,native,declarations
from .browser import verify
from .cash import verify_case


def reject_mutants(home):
    def reject(fn):
        try:
            fn()
        except (AssertionError,ValueError):
            return True
        raise ValueError("invalid perturbation passed")
    case=read(home/"receipts/1/summary.json")["cases"]["N2"]
    data=[read(home/"data/1"/k/"N2.json") for k in ("tickets","carrier","own")]
    rate=read(home/"receipts/rate.json")
    def compute(c,d):
        return verify_case(c,*d,rate,1,"N2")
    check(compute(case,data)["ok"],"reference payment")
    corrupt=deepcopy(case)
    corrupt["finance"]["profit"]+=1
    money=reject(lambda:compute(corrupt,data))
    rows,buses,trips=deepcopy(data)
    trips[0]["ids"].append(trips[0]["ids"][0])
    twice=reject(lambda:compute(case,(rows,buses,trips)))
    model,results,_,_=native(home,"1")
    arm=next(a for a in model["scenarios"] if a["id"]=="N2")
    raw=results["N2"]
    check(audit(model,arm,raw)["operations"]>0,"chronology reference")
    raw["events"][0][0]+=1
    second=reject(lambda:audit(model,arm,raw))
    groups=read(home/"data/groups.json")
    ref=next(z for b,z in zip(read(home/"data/anchors.json"),groups["depart"],strict=True) if b["ref"]=="H09")
    declarations(model,arm,ref,groups)
    arm["selected"]=[]
    order=reject(lambda:declarations(model,arm,ref,groups))
    return dict(oneFen=money,oneSecond=second,duplicate=twice,missingReservation=order)


def check_research(here):
    research=here/"research"
    report=read(research/"evidence_manifest.json")
    check(report["files"] and len(report["files"])==report["file_count"],"empty study")
    for row in report["files"]:
        src=(research/row["path"]).resolve()
        check(src.is_relative_to(research.resolve()) and src.is_file() and digest(src)==row["sha256"],"study hash")


def run(package):
    with Run("acceptance","acceptance "+package,files(),package=package) as r:
        info=read(r.get(package,"package.json","package"))
        path=r.get(package,ZIP,"package")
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
        check_research(here)
        args=[sys.executable,"-B","-I","-S","-X","utf8","verify_delivery.py"]
        r.note("Detached Python, standard library only, replaying the sealed evidence")
        log=r.private/"verify.log"
        with log.open("xb") as output:
            subprocess.run(args,cwd=here,stdout=output,stderr=subprocess.STDOUT,check=True,timeout=600)
        result=json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
        check(result==dict(technical="PASS",business="NO_GO",production=False,optimization=False,
            cases=12,orderChecks=256398,carrierChecks=68111,truckChecks=36,totalJobs=1467575,pairs=8,tables=10,
            tableRows=544,layerChecks=3940,contracts=14,financialWindows=148235,savings=27710,ceilings=240),
            "unexpected replay result")
        check(all(result[k]==q[k] for k in ("cases","orderChecks","carrierChecks","truckChecks","pairs","tables",
              "totalJobs","tableRows")),"quality record mismatch")
        bad=reject_mutants(here)
        r.note("Checking the extracted offline UI and its downloads")
        site=verify(here/NAME,read(here/"data/feed.json"),r.private,True)
        check(site["sha"]==read(here/"receipts/browser.json")["sha"] and not site["network"],"browser receipt")
        check(walk(here)==expected,"modified extraction")
        receipt=dict(**result,sha256=info["sha256"],index=info["index"],files=num,
            zipBytes=info["zipBytes"],version=info["version"],quality=info["quality"],package=package,
            tests=q["passed"],subtests=q["subtests"],site=site,adverse=bad,
            independentData=False,holdout=False,dispatch=False,command="python "+" ".join(args[1:]))
        dump(r.out/"acceptance.json",receipt)
        r.note("Technical PASS / business NO_GO, offline evidence accepted")


if __name__=="__main__":
    run(sys.argv[1])
