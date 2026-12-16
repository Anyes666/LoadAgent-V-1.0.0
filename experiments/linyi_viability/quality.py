"""Evidence review after all scenarios are frozen. No AnyLogic or service starts."""
import ast
import re
import subprocess
import sys
from urllib.parse import unquote
from .archive import ROOT,HERE,UI,DOC,CONTROL,OUT,VERSION,Run,check,read,dump,digest,parent
from .audit import FROZEN
from .tables import source
from .web import NAME,TABLE,feed
from .mechanisms import INDEX
from .proof import SEAL,MECH
EXHIBITS=read(HERE/"exhibits.json")
TESTS={k:sorted((ROOT/"tests").glob("test_linyi_"+k+"*.py")) for k in ("viability","own","modes","calibration")}


def files():
    code=[p for d in (HERE,UI,DOC) for p in d.rglob("*")
          if p.is_file() and not set(p.parts)&{"__pycache__",".pytest_cache"}]
    return sorted(code+[ROOT/"experiments/linyi_automation/browser_check.py",ROOT/"experiments/linyi_operations/income.py"]+[f for group in TESTS.values() for f in group]+
                  [ROOT/k for k in ("package.json","package-lock.json","tsconfig.json")])


def links(folder):
    docs=sorted(folder.glob("*.md"))
    check(len(docs)==5 and len(list((folder/"figures").glob("*.svg")))==2,"missing reports")
    n=0
    for f in docs:
        src=f.read_text(encoding="utf-8")
        check("TODO" not in src and "\ufffd" not in src and src.count("```")%2==0,"report formatting")
        for rel in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)",src):
            if rel.startswith("#"):
                continue
            dst=(f.parent/unquote(rel.split("#")[0].strip("<>"))).resolve()
            check(dst.is_relative_to(folder.resolve()) and dst.is_file(),"broken link "+rel)
            n+=1
    check(n>=10,"missing report links")
    return n


def history(r):
    rows=[]
    for p in sorted(OUT.glob("RUN_*")):
        if p==r.out:
            continue
        path=r.pin("record/"+p.name,p/"manifest.json",origin="prior attempt")
        m=read(path)
        check(m["algorithm_version"]==VERSION and m["run_id"]==p.name and
              all(m[k] is False for k in ("production","optimization","dispatch_authorized")),"research scope")
        if m["status"]=="SUCCESS":
            parent(p.name,verify=True)
        else:
            check(m["status"]=="FAILED" and m["exit_code"]!=0 and
                  (CONTROL/p.name/"failure.log").is_file(),"failed attempt evidence")
        rows.append(dict(run=p.name,sha256=digest(path),status=m["status"],code=m["exit_code"],
              mode=m["mode"],start=m["start_time"],end=m["end_time"],command=m["command"]))
    dump(r.out/"history.json",rows)
    return rows


def tests(r,group,subset):
    check(subset,"missing test group")
    cmd=[sys.executable,"-B","-X","utf8","-m","pytest","-p","no:cacheprovider","-q",
         *(f.relative_to(ROOT).as_posix() for f in subset)]
    path=r.private/(group+".log")
    with path.open("xb") as log:
        subprocess.run(cmd,cwd=ROOT,check=True,stdout=log,stderr=subprocess.STDOUT,timeout=300)
    end=path.read_text(encoding="utf-8",errors="replace").strip().splitlines()[-1]
    passed=re.search(r"(\d+) passed",end)
    sub=re.search(r"(\d+) subtests passed",end)
    check(passed and not re.search(r"failed|error|skipped|xpass|xfail",end,re.I),"test status")
    r.note(group+" / "+end)
    return dict(count=int(passed[1]),subtests=int(sub[1]) if sub else 0,summary=end,files=len(subset),
                command="python "+" ".join(cmd[1:]))


def audit(r):
    for tag,h in {**EXHIBITS["pins"], **INDEX["hashes"], MECH:SEAL,**FROZEN["pins"]}.items():
        r.seal(tag,h)
    f=source(r)
    check(f==read(feed(r)),"stale reports")
    report=read(r.get(TABLE,"tablebook.json"))["files"]
    check(len(report)==10 and all(digest(r.get(TABLE,"表格/"+name))==v["sha"] for name,v in report.items()),"exports")
    for p in (DOC/"figures").glob("*.svg"):
        check(digest(p)==digest(r.get(EXHIBITS["figures"],"figures/"+p.name)),"figure changed")
    page=read(r.get(EXHIBITS["site"],"build.json"))
    browser=read(r.get(EXHIBITS["browser"],"browser.json"))
    check(page["types"]==page["workspace"]=="PASS" and page["sha256"]==browser["sha"]==
          digest(r.get(EXHIBITS["site"],"交付/"+NAME)) and not browser["faults"] and not browser["network"]
          and len(browser["viewport"])==15 and browser["checks"]==dict(comparisons=8,events=24,waits=96,prices=11,
                  downloads=14,conditions=240,rights=6) and page["payload"]==digest(feed(r)),"UI evidence")
    for key in ["site","browser"]:
        hs=parent(EXHIBITS[key])[2]["source_hashes"]
        check(all(hs[k]==v for k,v in r.m["source_hashes"].items() if k.startswith("src/linyiViability/")),"stale code")
    for task in [*FROZEN["native"].values(),INDEX["screens"],MECH,*INDEX["audit"].values(),TABLE,
                 EXHIBITS["site"],EXHIBITS["browser"],EXHIBITS["figures"],EXHIBITS["attribution"]]:
        prior=parent(task)[2]["source_hashes"]
        check(all(r.m["source_hashes"].get(k)==v for k,v in prior.items()
              if k.startswith(("experiments/linyi_viability/","experiments/linyi_own/","tests/test_linyi_viability"))),
              "outdated "+task)
    pairs=[(d,k,p) for d,page in f["windows"].items() for k,p in page["pairs"].items()]
    scenarios=[s for page in f["windows"].values() for s in page["cases"].values()]
    check([(d,k) for d,k,p in pairs if p["conditional"]]==[("30","N2")],"business gate")
    sc=next(v for v in f["stats"] if (v["clock"],v["scope"],v["length"],v["side"])==("EXT","ALL",17500,"FREE"))
    check((sc["maxA"],sc["maxDirect"],sc["gainMax"],sc["gainAtA"])==(1227832,578325,-64623,-67837) and
        all(not row["coverDirect"] and not row.get("positive") for row in f["stats"]),"published exclusions")
    delta=read(r.get(EXHIBITS["attribution"],"identity.json"))["result"]["30"]["N2"]
    check((delta["noOriginal"],delta["sameOriginal"],delta["withAdded"],delta["rightsOnly"],delta["addOnly"])==
        (13024925,14609160,14620332,1584235,11172),"baseline effect")
    return dict(cases=len(scenarios),pairs=len(pairs),orderChecks=sum(x["n"] for x in scenarios),
              carrierChecks=sum(x["supply"]["used"] for x in scenarios),truckChecks=sum(x["trips"] for x in scenarios),
              totalJobs=sum(x["operationCount"] for x in scenarios),tables=len(report),
              tableRows=sum(a["rows"] for a in report.values()),figures=2,native=len(FROZEN["native"]),
              browser=EXHIBITS["browser"],site=EXHIBITS["site"])


def run():
    with Run("quality","quality",files(),exhibits=EXHIBITS) as r:
        r.note("Verifying successful receipts and preserving failures")
        records=history(r)
        for p in files():
            if p.suffix==".py":
                ast.parse(p.read_text(encoding="utf-8-sig"))
        count=links(DOC)
        base=audit(r)
        results={group:tests(r,group,subset) for group,subset in TESTS.items()}
        out=dict(technical="PASS",business="NO_GO",release=False,holdout=False,optimization=False,
                 previous=len(records),failed=[i["run"] for i in records if i["status"]=="FAILED"],
                 tests=results,passed=sum(v["count"] for v in results.values()),
                 subtests=sum(v["subtests"] for v in results.values()),links=count,**base)
        dump(r.out/"quality.json",out)
        r.note(f'{out["passed"]} passed and {out["subtests"]} subtests. Internal PASS / business NO_GO')


if __name__=="__main__":
    run()
