"""Write-once local archive of sealed ledgers, code, tests, model output and diagrams."""
import shutil
import sys
from zipfile import ZipFile,ZIP_DEFLATED
from .archive import ROOT,OUT,STUDY,VERSION,DOC,CONTROL as PRIVATE,Run,read,digest,dump,walk,check,parent
from .quality import files,links,TESTS,audit,BROWSER,BUILD,TABLE,CHARTS
from .web import NAME
from .receipts import RECEIPTS,PRIVATE as DETAIL,PLAN
from .inputs import SPEC
from .cohorts import inventory as sources
from .verify_release import inventory

ZIP="LoadAgent_临沂装载包装与采购_"+VERSION+".zip"


def cp(source,dst):
    check(source.is_file() and not source.is_symlink(),"copy source")
    dst.parent.mkdir(parents=True,exist_ok=True)
    with source.open("rb") as src,dst.open("xb") as target:
        shutil.copyfileobj(src,target,1024**2)
    check(digest(source)==digest(dst),"copy hash")


def originals(r,q,home):
    rows=read(r.get(q,"history.json","quality"))
    rows=rows+[dict(run=q,sha256=digest(OUT/q/"manifest.json"),status="SUCCESS")]
    for row in rows:
        tag=row["run"]
        p=OUT/tag
        dst=home/"runs"/tag
        f=r.pin("history/"+tag,p/"manifest.json",row["sha256"],"frozen manifest")
        m=read(f)
        check(m["run_id"]==tag and m["status"]==row["status"] and m["algorithm_version"]==VERSION,"trial identity")
        cp(f,dst/"manifest.json")
        for key in ("config.json","progress.json"):
            cp(r.pin("record/"+tag+"/"+key,p/key,m["outputs"][key],"run setup"),dst/key)
        # Preserve source variants and explicit failure receipts.
        if m["status"]=="FAILED":
            detail=PRIVATE/tag/"failure.log"
            cp(r.pin("failure/"+tag,detail,origin="rejected attempt"),dst/"failure.log")
        for k,v in m["source_hashes"].items():
            if r.m["source_hashes"].get(k)!=v:
                cp(r.pin("variant/"+tag+"/"+k,p/"source"/k,v,"source variant"),dst/"source"/k)
    return len(rows)


def evidence(r,folder):
    f=r.pin("study/index",STUDY/"evidence_manifest.json",origin="research evidence")
    cp(f,folder/f.name)
    files=read(f)["files"]
    for ent in files:
        k=ent["path"]
        src=(STUDY/k).resolve()
        check(src.is_relative_to(STUDY.resolve()),"study path")
        cp(r.pin("study/file/"+k,src,ent["sha256"],"research evidence"),folder/k)
    check((folder/"claims.csv").exists() and read(folder/"run_contract.json")["status"]=="NO_GO","study decision")
    return len(files)


def package(q):
    with Run("package","delivery "+q,files(),quality=q,delivery=ZIP) as r:
        quality=read(r.get(q,"quality.json","quality"))
        check(quality["technical"]=="PASS" and quality["business"]=="NO_GO","quality receipt")
        check(r.m["source_hashes"]==parent(q)[2]["source_hashes"],"post-review code change")
        audit(r)
        home=r.private/"交付"
        rec=home/"receipts"
        data=home/"data"
        r.note("Pinning receipts and source snapshots")
        n=originals(r,q,home)
        count=evidence(r,home/"research")
        for k in sorted(r.m["source_hashes"]):
            cp(r.get(q,"source/"+k),home/"source"/k)
        for f in DOC.rglob("*"):
            if f.is_file():
                cp(r.get(q,"source/"+f.relative_to(ROOT).as_posix()),home/f.relative_to(DOC))
        cp(r.get(BUILD,"交付/"+NAME,"site"),home/NAME)
        check(links(home)==quality["links"],"portable links")
        for k in ("quality.json","history.json",*(t+".log" for t in TESTS)):
            cp(r.get(q,k),rec/k)
        r.note("Copy approved development inputs and positional records")
        for k,p in sources(r).items():
            cp(p,data/(k+".json"))
        for key,tag in {**RECEIPTS,"build":BUILD,"browser":BROWSER,"charts":CHARTS,"tablebook":TABLE}.items():
            cp(r.get(tag,key+".json"),rec/(key+".json"))
        for key,tag in {**DETAIL,**{x["code"]:PLAN for x in SPEC["scenarios"]}}.items():
            cp(r.get(tag,key+".json"),home/"detail"/(key+".json"))
        handles=read(rec/"tablebook.json")["files"]
        for file in handles:
            cp(r.get(TABLE,"tables/"+file),home/"tables"/file)
        for k in parent(BROWSER)[2]["private_hashes"]:
            if k.startswith("screen_") and k.endswith(".png") and k.split("_")[1] in ("1440","390"):
                cp(r.get(BROWSER,k),rec/"screens"/k)
        cp(home/"source/experiments/linyi_loading_rules/verify_release.py",home/"verify_release.py")
        r.note("Checking inventory and writing controlled archive")
        listing=walk(home)
        dump(home/"sha256.json",listing)
        check(inventory(home)==len(listing),"inventory")
        archive=r.private/ZIP
        size=0
        with ZipFile(archive,"x",compression=ZIP_DEFLATED,compresslevel=5) as z:
            for k in sorted([*listing,"sha256.json"]):
                z.write(home/k,k)
                size+=(home/k).stat().st_size
        result=dict(archive=ZIP,files=len(listing)+1,bytes=size,zipBytes=archive.stat().st_size,sha256=digest(archive),
                    index=digest(home/"sha256.json"),quality=q,records=n,study=count,version=VERSION,
                    distribution="local only",technical="PENDING_EXTRACTION",business="NO_GO")
        dump(r.out/"package.json",result)
        r.note("Package written. Awaiting independent physical extraction.")


if __name__=="__main__":
    package(sys.argv[1])
