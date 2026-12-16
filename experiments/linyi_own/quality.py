"""Evidence review after all scenarios are frozen. No AnyLogic or service starts."""
import ast
import re
import subprocess
import sys
from urllib.parse import unquote
from .archive import ROOT,HERE,UI,DOC,CONTROL,OUT,VERSION,Run,check,read,dump,digest,parent
from .cohort import cohorts,SEALED,ARMS,AUDITS
from .tables import trusted,RUNS
from .web import proof,NAME

EXHIBITS=read(HERE/"exhibits.json")
TESTS={k:sorted((ROOT/"tests").glob("test_linyi_"+k+"*.py")) for k in ("own","modes","calibration")}


def files():
    code=[p for d in (HERE,UI,DOC) for p in d.rglob("*")
          if p.is_file() and not set(p.parts)&{"__pycache__",".pytest_cache"}]
    return sorted(code+[f for group in TESTS.values() for f in group]+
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


def run():
    with Run("quality","quality",files(),exhibits=EXHIBITS,web=RUNS) as r:
        records=history(r)
        for tag,sha in EXHIBITS["pins"].items():
            check(digest(OUT/tag/"manifest.json")==sha,"exhibit receipt")
        for p in files():
            if p.suffix==".py":
                ast.parse(p.read_text(encoding="utf-8-sig"))
        count=links(DOC)
        for p in (DOC/"figures").glob("*.svg"):
            check(digest(p)==digest(r.get(EXHIBITS["figures"],"figures/"+p.name,"figures")),"chart")
        tables=read(r.get(EXHIBITS["tables"],"table_counts.json","tables"))
        check(len(tables)==14 and min(tables.values())>0,"table coverage")
        cases=cohorts(r)
        pair,_,_=proof(r)
        browser,control=trusted(r)
        site=read(r.get(RUNS["site"],"build.json","site"))
        check(site["types"]==site["workspace"]=="PASS" and site["payload"]==digest(r.get(RUNS["feed"],"feed.json")) and
              site["sha256"]==browser["file"]==digest(r.get(RUNS["site"],"交付/"+NAME)) and
              browser["offline"] and browser["protocols"]=={"file":1} and
              browser["checks"]==dict(pairs=8,carChecks=182,upperChecks=80,downloads=8,ledgers=36,responsive=25),
              "site evidence")
        for t in (RUNS["browser"],RUNS["site"]):
            pins=parent(t)[2]["source_hashes"]
            check(all(pins[k]==s for k,s in r.m["source_hashes"].items() if k.startswith("src/linyiOwn/")),"site source")
        for t in SEALED["native"]+[SEALED["firstRepeat"]]:
            meta=read(r.get(t,"engine.json","native"))
            check(meta["inputs"]==SEALED["inputs"],"native ancestry")
            pins=parent(t)[2]["source_hashes"]
            check(all(pins[k]==r.m["source_hashes"][k] for k in pins if k.startswith("experiments/linyi_own/")
                      and not k.endswith("/archive.py")),"native inputs or code mismatch")
        check(len(control["cases"])==36 and control["orderChecks"]==622017 and control["residual"]==0 and
              sum(len(w["pairs"]) for w in pair.values())==24,"ledger")
        for d,c in cases.items():
            check(list(c)==ARMS and c["LOCAL"]["own"]==0,"local control")
            for a,y in pair[str(d)]["pairs"].items():
                b=c[y["prior"]]
                check(c[a]["baseBatchHash"]==b["baseBatchHash"] and c[a]["finance"]["revenue"]==b["finance"]["revenue"]
                      and y["gain"]==c[a]["finance"]["profit"]-b["finance"]["profit"]==sum(y["items"].values()),"pair")
        check(pair["30"]["pairs"]["WROOM"]["gain"]==-73764 and cases[30]["WROOM"]["own"]==5,"business finding")
        r.note("Independent controls and all original manifests checked")
        status={k:tests(r,k,v) for k,v in TESTS.items()}
        out=dict(technical="PASS",business="NO_GO",release=False,holdout=False,optimization=False,
                 previous=len(records),failed=[i["run"] for i in records if i["status"]=="FAILED"],
                 tests=status,passed=sum(v["count"] for v in status.values()),
                 subtests=sum(v["subtests"] for v in status.values()),links=count,
                 site=RUNS["site"],browser=RUNS["browser"],cases=len(control["cases"]),
                 orderChecks=control["orderChecks"],tables=len(tables),pairs=24,native=5,figures=3)
        dump(r.out/"quality.json",out)
        r.note(f'{out["passed"]} passed, {out["subtests"]} subtests. Technical PASS / business NO_GO')


if __name__=="__main__":
    run()
