"""Batch audit of unmodified parent evidence, the viewer and identical hashes."""
import ast
import re
import subprocess
import sys
from urllib.parse import unquote
from .archive import ROOT,HERE,UI,DOC,CONTROL,OUT,VERSION,Run,check,read,dump,digest,parent
from .receipts import book
from .web import TABLE,TAGSHA,NAME,feed
from .browser import BUILD,SHA
from .cohorts import source_seal
from .verify_release import embedded,same
TESTS={k:sorted((ROOT/"tests").glob("test_linyi_"+k+"*.py")) for k in
       ("loading_rules","economics","viability","own","modes","calibration")}
BROWSER="RUN_20261216_031049_browser"
B_PIN="2737494cd17815b28df2998184b30babca8c24d025c66c665488b2d7d1c5a8f3"
CHARTS="RUN_20261216_031359_charts"
C_PIN="4eee97cd1d4319bbca7ae4ab00725b79d03be8045c95d6efb1b0498acfe1d331"


def files():
    code=[p for d in (HERE,UI,DOC) for p in d.rglob("*")
          if p.is_file() and not set(p.parts)&{"__pycache__",".pytest_cache"}]
    return sorted(code+[ROOT/"experiments/linyi_automation/browser_check.py"]+[f for group in TESTS.values() for f in group]+
                  [ROOT/k for k in ("package.json","package-lock.json","tsconfig.json")])


def links(folder):
    docs=sorted(folder.glob("*.md"))
    check(len(docs)==5 and len(list((folder/"figures").glob("*.svg")))==4,"missing reports")
    n=0
    for f in docs:
        src=f.read_text(encoding="utf-8")
        check("TODO" not in src and "\ufffd" not in src and src.count("```")%2==0,"report formatting")
        for rel in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)",src):
            if rel.startswith("https://"):
                check(rel in ("https://www.imo.org/en/ourwork/safety/pages/ctu-code.aspx",
                              "https://unece.org/sites/default/files/2023-09/CTU_Code_English.pdf"),"reference")
                continue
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
    for tag,key,mode in ((TABLE,TAGSHA,"tables"),(BUILD,SHA,"site"),(BROWSER,B_PIN,"browser"),(CHARTS,C_PIN,"charts")):
        source_seal(r,tag,key,mode)
    f=book(r)
    for p in HERE.glob("*.py"):
        ast.parse(p.read_text(encoding="utf8"))
    page=read(feed(r))
    receipt=read(r.get(TABLE,"tablebook.json"))
    need_file=r.get(BUILD,"交付/"+NAME)
    site=read(r.get(BUILD,"build.json"))
    browser=read(r.get(BROWSER,"browser.json"))
    same(embedded(need_file),page,"embedded receipts")
    check(site["sha256"]==digest(need_file)==browser["sha"] and browser["requests"]==["file"] and
          site["types"]==site["workspace"]=="PASS" and not browser["errors"],"bundle")
    for file,row in receipt["files"].items():
        p=r.get(TABLE,"tables/"+file)
        check(digest(p)==row["sha256"],"table hash")
        if file in page["exports"]:
            check(p.read_bytes()==page["exports"][file].encode("utf-8-sig"),"download changed")
    for file,v in read(r.get(CHARTS,"charts.json"))["files"].items():
        check(digest(DOC/"figures"/file)==digest(r.get(CHARTS,file))==v["sha256"],"figure")
    check(f["reproduced"]["combined"]=="PASS" and f["lock"]["inputs"] and
          all(not u["saved"] and not u["covers"] for u in f["layouts"].values()),"claim 1")
    check(f["common"]["P"]["raised"]==0 and f["common"]["P"]["addedAlert"]==737 and
          f["books"]["C65"]["gain"]==646211 and f["purchase"]["zero"]==-7596 and
          f["delay"]["bounds"][1]["positive"]["lastSeconds"]==254,"claim 2")
    check(f["follow"]["common"] and f["follow"]["pointClocks"]==155 and all(
          not row["first_base"] and not row["call_base"] and not row["exit_base"] for row in f["follow"]["rows"]),
          "claim 3")
    check(not f["anchors"]["scope"]["operatingApproval"] and not page["release"],"scope violation")
    return dict(links=links(DOC),summaryTables=len(receipt["files"]),csvRows=receipt["rows"],
             browser=browser["checks"],sha256=site["sha256"],figures=4)


def run():
    with Run("quality","quality",files(),suites=list(TESTS),productionTouched=False) as r:
        r.note("Verify source snapshots, inputs, reports, all attempts and checksums")
        rows=history(r)
        checked=audit(r)
        result={k:tests(r,k,g) for k,g in TESTS.items()}
        summary=dict(**checked,passed=sum(x["count"] for x in result.values()),
            subtests=sum(x["subtests"] for x in result.values()),tests=result,prior=len(rows),
            failed=[v["run"] for v in rows if v["status"]!="SUCCESS"],technical="PASS",business="NO_GO",
            realApproval=False,production=False,optimization=False,holdout=False)
        dump(r.out/"quality.json",summary)
        r.note(f'{summary["passed"]} tests and {summary["subtests"]} subtests passed')


if __name__=="__main__":
    run()
