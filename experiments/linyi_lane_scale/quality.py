"""Local ledger reconciliation and focused research-regression evidence."""
from pathlib import Path
import ast
import re
import sys
import subprocess
from .archive import (Run,HERE,ROOT,DOC,OUT,CONTROL,VERSION,check,parent,read,dump,digest,secured)
from .figures import BR,prior
from .web import TB,FILES
from .preview import UI_BUILD
from .exports import JT
from .verify_release import embedded,equal
from .distribution import links

FG="RUN_20261216_102638_charts"
F_SHA="d28b1f6f88afc0961b8ed5d9f678633494b77fb9f04e0af386ce004837ef05f4"
SUITES={k:sorted((ROOT/"tests").glob("test_linyi_"+k+"*.py")) for k in
        ("lane_scale","loading_rules","economics","viability","own","modes","calibration")}


def files():
    return [*FILES,*(f for group in SUITES.values() for f in group),
            *(p for p in DOC.rglob("*") if p.is_file())]


def history(r):
    rows=[]
    for p in sorted(OUT.glob("RUN_*")):
        if p==r.out:
            continue
        tag=p.name
        m=read(r.pin("attempt/"+tag,p/"manifest.json",origin="all preceding attempts"))
        check(m["algorithm_version"]==VERSION and m["run_id"]==tag and not any(
            m[x] for x in ("production","optimization","dispatch_authorized","heldout")),"run policy")
        if m["status"]=="SUCCESS":
            parent(tag,verify=True)
        else:
            check(m["status"]=="FAILED" and m["exit_code"]!=0
                  and "failure.log" in m["private_hashes"],"failed attempt")
            for path,values in ((p,m["outputs"]),(CONTROL/tag,m["private_hashes"])):
                for k,h in values.items():
                    check(digest(secured(path,k))==h,"prior attempt changed")
        rows.append(dict(run=tag,sha256=digest(p/"manifest.json"),status=m["status"],code=m["exit_code"],
          mode=m["mode"],start=m["start_time"],end=m["end_time"],command=m["command"]))
    dump(r.out/"history.json",rows)
    return rows


def tests(r,key,group):
    check(group,"missing regression group")
    args=[sys.executable,"-B","-X","utf8","-m","pytest","-p","no:cacheprovider","-q",
          *(p.relative_to(ROOT).as_posix() for p in group)]
    log=r.private/(key+".log")
    with log.open("xb") as stream:
        subprocess.run(args,cwd=ROOT,check=True,stdout=stream,stderr=subprocess.STDOUT,timeout=250)
    last=log.read_text(encoding="utf8").strip().splitlines()[-1]
    p=re.search(r"(\d+) passed",last)
    sub=re.search(r"(\d+) subtests passed",last)
    check(p and not re.search("failed|error|skipped|xfail|xpass",last,re.I),"regression suite "+key)
    r.note(key+" / "+last)
    return dict(files=len(group),count=int(p[1]),subtests=int(sub[1]) if sub else 0,
                summary=last,command="python "+" ".join(args[1:]))


def validate(r):
    for p in HERE.glob("*.py"):
        ast.parse(p.read_text(encoding="utf-8"))
    html,feed=prior(r)
    r.seal(FG,F_SHA,"charts")
    chart=read(r.get(FG,"check.json"))
    for k,v in chart.items():
        check(not v["errors"] and digest(DOC/"figures"/k)==v["sha256"]==
              digest(r.get(FG,"figures/"+k)),"changed figure")
    check(len(chart)==4,"figure count")
    p,sha=embedded(html)
    equal(p,feed,"payload")
    equal(feed["joint"],read(r.get(JT,"coupled.json")),"joint")
    build=read(r.get(UI_BUILD,"build.json"))
    view=read(r.get(BR,"browser.json"))
    table=read(r.get(TB,"tablebook.json"))
    check(sha==table["feed"]==build["payload"] and digest(html)==view["html"]==build["sha256"]
        and build["types"]==build["workspace"]=="PASS" and not view["errors"]
        and set(view["requests"])=={"file"} and view["layouts"]==24 and view["downloads"]==26
        and view["jointRates"]==48 and view["grid"]==96 and view["routes"]==32 and view["offers"]==6
        and view["negativePayload"] and view["reducedMotion"] and view["keyboard"],"browser receipt")
    for k,line in feed["exports"].items():
        check(r.get(TB,"tables/"+k).read_bytes()==line.encode("utf8"),"table drift")
    z=feed["proof"]
    check(z["strict"]["marginCap"]==247952 and z["legacyTight"]["remaining"]==0
          and feed["ledger"]["totals"]["profitFen"]==13024925 and feed["release"] is False
          and feed["joint"]["conditions"]["combined"]["maximumRateFenPerBillableTonne"]==23483
          and not feed["joint"]["authorized"],"claim boundary")
    return dict(markdownLinks=links(DOC),tables=len(feed["exports"]),csvRows=table["total"],charts=len(chart),
        payload=sha,page=digest(html),browser={k:v for k,v in view.items() if k!="dimensions"})


def main():
    with Run("quality","quality",extra=files(),suites=list(SUITES)) as r:
        r.note("Verify earlier attempts, failed controls, graphs, embedded source and downloads")
        rows=history(r)
        checks=validate(r)
        results={k:tests(r,k,group) for k,group in SUITES.items()}
        summary=dict(**checks,prior=len(rows),failed=[v["run"] for v in rows if v["status"]=="FAILED"],
            tests=results,passed=sum(s["count"] for s in results.values()),
            subtests=sum(s["subtests"] for s in results.values()),technical="PASS",
            business="NO_GO",release=False,optimization=False)
        dump(r.out/"quality.json",summary)
        r.note("Passed "+str(summary["passed"])+" tests")


if __name__=="__main__":
    main()
