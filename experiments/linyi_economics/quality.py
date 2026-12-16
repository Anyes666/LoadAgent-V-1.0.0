"""Evidence review after all scenarios are frozen. No AnyLogic or service starts."""
import ast
import re
import subprocess
import sys
from urllib.parse import unquote
from .archive import ROOT,HERE,UI,DOC,CONTROL,OUT,VERSION,Run,check,read,dump,digest,parent
from .receipts import book,PINS
from .web import NAME,TABLE,feed
from .tables import AUDIT,AUDIT_SHA
from .exports import tables,compact,encoded
EXHIBITS=read(HERE/"exhibits.json")
TESTS={k:sorted((ROOT/"tests").glob("test_linyi_"+k+"*.py")) for k in ("economics","viability","own","modes","calibration")}


def files():
    code=[p for d in (HERE,UI,DOC) for p in d.rglob("*")
          if p.is_file() and not set(p.parts)&{"__pycache__",".pytest_cache"}]
    return sorted(code+[ROOT/"experiments/linyi_automation/browser_check.py"]+[f for group in TESTS.values() for f in group]+
                  [ROOT/k for k in ("package.json","package-lock.json","tsconfig.json")])


def links(folder):
    docs=sorted(folder.glob("*.md"))
    check(len(docs)==5 and len(list((folder/"figures").glob("*.svg")))==3,"missing reports")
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
    for tag,h in {**EXHIBITS["pins"],AUDIT:AUDIT_SHA}.items():
        r.seal(tag,h)
    f=book(r)
    page=read(feed(r))
    downloads=page.pop("exports")
    check(page==compact(f) and len(downloads)==7,"stale viewer")
    report=read(r.get(TABLE,"tablebook.json"))["files"]
    exports=tables(f)
    check(len(report)==len(exports)==15 and set(exports)==set(report),"table names")
    for name,rows in exports.items():
        path=r.get(TABLE,"tables/"+name)
        check(path.read_bytes()==encoded(rows) and digest(path)==report[name]["sha256"],"table changed")
        if name in downloads:
            check(path.read_text(encoding="utf-8-sig")==downloads[name],"embedded table")
    for p in (DOC/"figures").glob("*.svg"):
        check(digest(p)==digest(r.get(EXHIBITS["figures"],p.name)), "figure changed")
    site=read(r.get(EXHIBITS["site"],"build.json"))
    browser=read(r.get(EXHIBITS["browser"],"browser.json"))
    check(site["types"]==site["workspace"]=="PASS" and site["sha256"]==browser["sha"]==
        digest(r.get(EXHIBITS["site"],"交付/"+NAME)) and site["payload"]==digest(feed(r)) and
        browser["errors"]==browser["externalRequests"]==0 and browser["rejectedFakeDigest"],"offline checks")
    for tag in [value[0] for value in PINS.values()]+[AUDIT,TABLE,*EXHIBITS["pins"]]:
        manifest=parent(tag)[2]
        check(all(r.m["source_hashes"].get(k)==v for k,v in manifest["source_hashes"].items()
                  if k.startswith(("experiments/linyi_economics/","experiments/linyi_viability/",
                    "experiments/linyi_own/","src/linyiEconomics/"))),"stale code "+tag)
    result=read(r.get(AUDIT,"audit.json"))
    check(result["technical"]=="PASS" and result["business"]=="NO_GO" and not result["optimization"],
          "independent verification")
    check([f["bridge"]["delta"][k] for k in ("cost","net","noWait")]==[19851592,0,-9252157] and
          f["detail"]["first"]["margin"]==296419 and len(f["upper"]["results"])==80 and
          [z["windows"] for z in f["point"]["cases"]]==[84,257,79] and
          all(not z["dailyCount"] and not z["lineCount"] for z in f["point"]["cases"]),
          "reported findings")
    return dict(tables=len(report),tableRows=sum(v["rows"] for v in report.values()),
           tickets=f["bridge"]["ext"]["n"],groups=result["groups"],trials=result["trials"],
           verified=result["verified"],better=result["better"],ledger=result["ledger"],
           windows=len(f["upper"]["results"]),definitionChecks=len(f["robust"]["rows"]),
           changeFen=f["bridge"]["delta"]["cost"],figures=3,site=EXHIBITS["site"],browser=EXHIBITS["browser"])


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
