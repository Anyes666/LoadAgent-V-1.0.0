"""Acceptance checks on sealed native runs, rates, documents, tests and failed runs."""
from pathlib import Path
import re,sys,subprocess,json,ast
from urllib.parse import unquote
from .archive import Run,read,check,digest,dump,parent,ROOT,HERE,UI,DOC,OUT,CONTROL,STUDY,PLAN
from .data import S,resources
from .tables import OUT as PRODUCTS,EXTRA

WEB=read(HERE/"replay.json")
ANNEX=read(HERE/"scope.json")
TABLES=read(HERE/"frozen.json")["tables"]
NATIVE=read(HERE/"calendar.json")["native"]
CERT=read(HERE/"supplement.json")
TESTS=sorted((ROOT/"tests").glob("test_linyi_modes*.py"))
PREVIOUS=sorted((ROOT/"tests").glob("test_linyi_calibration*.py"))
def files():
    return [p for folder in [HERE,UI,DOC] for p in folder.rglob("*")
                if p.is_file() and not set(p.parts)&{"__pycache__",".pytest_cache"}]+TESTS+PREVIOUS
def links(base):
    n=0
    for p in base.glob("*.md"):
        s=p.read_text(encoding="utf-8")
        check("TODO" not in s and "�" not in s,"unfinished report")
        for rel in re.findall(r"!?\[[^]]*\]\(([^)]+)\)",s):
            if rel.startswith(("https://","http://","#")):
                continue
            target=(p.parent/unquote(rel.split("#")[0]).strip("<>")).resolve()
            check(target.is_relative_to(base.resolve()) and target.is_file(),"broken link "+rel)
            n+=1
    check(n>=10,"link count")
    return n

def history(r):
    registry=[]
    for p in sorted(OUT.glob("RUN_*")):
        if p==r.out or not (p/"manifest.json").is_file():
            continue
        m=read(r.pin("record/"+p.name,p/"manifest.json",origin="previous result or failed attempt"))
        check(m["algorithm_version"]=="LY-MODE-1.0" and
              all(m[k] is False for k in ("production","optimization","dispatch_authorized")),"research scope drift")
        if m["status"]=="SUCCESS":
            parent(p.name,verify=True)
        else:
            check(m["status"]=="FAILED" and (CONTROL/p.name/"failure.log").is_file(),"failed-run evidence")
        registry.append(dict(run=p.name,sha256=digest(p/"manifest.json"),status=m["status"],code=m["exit_code"],
            mode=m["mode"],stage=m["stage"],start=m["start_time"],end=m["end_time"],command=m["command"],error=m.get("error")))
    dump(r.out/"history.json",registry)
    return registry

def run():
    with Run("quality","quality",files(),web=WEB,sources=S,outputs=PRODUCTS) as r:
        cases,supp,risk,spec=resources(r)
        registry=history(r)
        linked=links(DOC)
        r.note("Hash records checked; running local code and test gates")
        for p in files():
            if p.suffix==".py":
                ast.parse(p.read_text(encoding="utf-8"))
        status={}
        for title,subset in (("modes",TESTS),("prior",PREVIOUS)):
            command=[sys.executable,"-B","-X","utf8","-m","pytest","-p","no:cacheprovider","-q",*[str(p.relative_to(ROOT)) for p in subset]]
            with (r.private/(title+".log")).open("xb") as log:
                subprocess.run(command,cwd=ROOT,check=True,stdout=log,stderr=subprocess.STDOUT,timeout=300)
            lines=(r.private/(title+".log")).read_text(encoding="utf-8",errors="replace").strip().splitlines()
            passed=re.search(r"(\d+) passed",lines[-1])
            check(passed and all(t not in lines[-1] for t in ("failed","skipped","error","xpassed")),"test gate")
            status[title]=dict(count=int(passed[1]),note=lines[-1],files=len(subset),
                              command="python "+" ".join(command[1:]))
            r.note(lines[-1])
        for file in (DOC/"figures").glob("*.svg"):
            tag=ANNEX["annex"] if int(file.name[:2])>=7 else PRODUCTS["charts"]
            check(digest(file)==digest(r.get(tag,"figures/"+file.name)),"figure drift")
        for file in (DOC/"tables").glob("*.csv"):
            tag=ANNEX["annex"] if int(file.name[:2])>=11 else TABLES
            check(digest(file)==digest(r.get(tag,"tables/"+file.name)),"table drift")
        check(len(list(DOC.glob("*.md")))==6 and len(list((DOC/"figures").glob("*.svg")))==8 and
              len(list((DOC/"tables").glob("*.csv")))==9,"documentation completeness")
        audit=read(r.get(ANNEX["scope"],"contract_scope.json","scope"))
        note=read(r.get(ANNEX["annex"],"annex.json","annex"))
        check(len(audit["cases"])==8 and note["tables"]==[96,48],"annex completeness")
        cents=sum((item["floor"] or 0)>0 for cs in audit["cases"].values() for item in cs["ledger"]["cases"].values())
        build=read(r.get(WEB["site"],"build.json","site"))
        browser=read(r.get(WEB["browser"],"browser.json","browser"))
        check(build["revision"]==2 and browser["contractScopes"]==96 and browser["marginChecks"]==48
              and browser["nearbyCentChecks"]==cents,"annex replay")
        check(browser["uniformMinimum"]==len(risk["terms"]) and browser["tonneSeller"]==len(risk["quotes"]) and
              browser["uniformCeiling"]==sum(v["fixedMinimum"]["buyerMaximum"] is not None
              for v in risk["terms"].values()),"buyer/seller price coverage")
        for tag in (WEB["browser"],WEB["site"]):
            prev=parent(tag)[2]
            check(all(prev["source_hashes"][k]==v for k,v in r.m["source_hashes"].items()
                      if k.startswith("src/linyiModes/")),"React source drift")
        check(build["sha256"]==browser["fileHash"] and build["payload"]==digest(r.get(WEB["feed"],"feed.json","feed"))
             and len(browser["coverage"])==32 and browser["errors"]==[] and browser["requests"]=={"file":1},"browser proof")
        for k,v in dict(**NATIVE).items():
            if k!="repeat":
                r.get(v,"compare.json","native")
                r.get(CERT[k],"compare.json","witness")
        for p in TESTS:
            check(p.is_relative_to(ROOT/"tests"),"test scope")
        for label in cases:
            c=cases[label]
            check(c["n"]==c["left"]+c["sent"] and c["scan48"]==c["sent"] and
                c["gates"]["ownTrips"]==0 and c["gates"]["ownGoal"] is None and
                c["gates"]["jointBusiness"]=="NO_GO" and c["gates"]["optimization"] is False,"bad gate")
        result=dict(tests=status,links=linked,scenarios=len(cases),native=9,technical="PASS",business="NO_GO",
             contractScopes=96,marginChecks=48,nearbyCentChecks=cents,annex=ANNEX,
             research="conditional C4-E only",actualProfit=None,holdout=False,site=WEB["site"],
             failed=[a["run"] for a in registry if a["status"]=="FAILED"],separateChecks=["carrier","restraint","receipt"],
             production=False,optimization=False)
        dump(r.out/"quality.json",result)

if __name__=="__main__":
    run()
