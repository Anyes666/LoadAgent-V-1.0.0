"""Write-once local business evidence package. No raw source workbook is copied."""
import json
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from .archive import HERE,ROOT,OUT,STUDY,VERSION,DOC,Run,read,digest,dump,canonical,walk,check,parent
from .cohort import SEALED,AUDITS,ARMS,cohorts
from .web import NAME,TAGS,proof
from .tables import trusted,RUNS
from .quality import EXHIBITS,files,links,TESTS
from .verify_delivery import inventory

ZIP="LoadAgent_临沂自主组车_"+VERSION+".zip"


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
        dst=home/"receipts/history"/tag
        f=r.pin("history/"+tag,p/"manifest.json",row["sha256"],"frozen manifest")
        m=read(f)
        check(m["run_id"]==tag and m["status"]==row["status"] and m["algorithm_version"]==VERSION,"trial identity")
        cp(f,dst/"manifest.json")
        for key in ("config.json","progress.json"):
            cp(r.pin("record/"+tag+"/"+key,p/key,m["outputs"][key],"run setup"),dst/key)
        # Variants include the original fleet label, the additional private reader and rejected UI versions.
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
        cohorts(r)
        proof(r)
        trusted(r)
        home=r.private/"交付"
        rec=home/"receipts"
        r.note("Pinning original receipts and actual code snapshots")
        n=originals(r,q,home)
        count=evidence(r,rec/"study")
        for k in sorted(r.m["source_hashes"]):
            cp(r.get(q,"source/"+k),home/"source"/k)
        for f in DOC.rglob("*"):
            if f.is_file():
                cp(r.get(q,"source/"+f.relative_to(ROOT).as_posix()),home/f.relative_to(DOC))
        for f in ("sweep.py","verify_cash.py","verify_delivery.py"):
            cp(home/"source"/HERE.relative_to(ROOT)/f,home/f)
        cp(r.get(RUNS["site"],"交付/"+NAME),home/NAME)
        check(links(home)==quality["links"],"report links")
        for k in ("quality.json","history.json",*(t+".log" for t in TESTS)):
            cp(r.get(q,k),rec/k)
        for k in ("profiles","orders","anchors","CONT_vehicles","CONT_economics","CONT_support","road_posthoc","pools"):
            cp(r.sealed("data/"+k+".json"),home/"data"/(k+".json"))
        for k in ("summary","quality","design","rights"):
            cp(r.sealed("evidence/"+k+".json"),rec/"prior"/(k+".json"))
        dump(rec/"rate.json",read(rec/"prior/summary.json")["rate"])
        origin=read(r.get(SEALED["register"],"lock.json","register"))["origin"]
        for tag,keys in ((origin,["origin.json"]),(SEALED["register"],["lock.json"]),
             (SEALED["inputs"],["upper.json","windows.json"]),(TAGS["bridge"],["bridge.json"]),
             (TAGS["terms"],["terms.json"]),(TAGS["qualify"],["scope.json"]),(RUNS["controls"],["controls.json"]),
             (RUNS["feed"],["receipt.json"]),(RUNS["site"],["build.json"]),(RUNS["browser"],["browser.json"]),
             (EXHIBITS["tables"],["table_counts.json"]),(EXHIBITS["figures"],["layout.json"])):
            for k in keys:
                cp(r.get(tag,k),rec/k)
        cp(r.get(origin,"limits.json"),home/"data/limits.json")
        for tag in (SEALED["inputs"],*TAGS.values()):
            for k in parent(tag)[2]["private_hashes"]:
                if k.endswith(".json"):
                    cp(r.private_file(tag,k),home/"data"/k)
        for k in parent(RUNS["browser"])[2]["private_hashes"]:
            if k.endswith(".png"):
                cp(r.get(RUNS["browser"],k),home/"screens"/k)
        for name in read(rec/"table_counts.json"):
            k="tables/"+name+".csv"
            cp(r.get(EXHIBITS["tables"],k,"tables"),home/k)
        ticks={}
        for d,tag in zip([*AUDITS,"repeat1"],[*SEALED["native"],SEALED["firstRepeat"]],strict=True):
            r.note("Copying native model and events, "+str(d))
            base=home/"AnyLogic"/str(d)
            src=r.get(tag,"engine.json","native")
            meta=read(src)
            cp(src,rec/str(d)/"runner.json")
            cp(r.get(tag,meta["model"]),base/"LinyiWarehouseDES.alp")
            for k in ("clock.json","result.json","engine.json","complete.txt"):
                cp(r.get(tag,meta["run"]+"/"+k),base/k)
            check(read(base/"engine.json")==meta["evidence"],"engine output identity")
            if d=="repeat1":
                continue
            ticks[str(d)]=canonical(read(r.sealed(f"data/upstream/D2/{d}/result.json"))["EXT"]["events"])
            t=AUDITS[d]
            cp(r.get(t,"summary.json"),rec/str(d)/"summary.json")
            for arm in ARMS:
                k="usage/"+arm+".json"
                cp(r.get(t,k),rec/str(d)/k)
                for key in ("tickets","carrier","own"):
                    k=key+"/"+arm+".json"
                    cp(r.private_file(t,k,"audit"),home/"data"/str(d)/k)
        dump(rec/"acceptance_scope.json",dict(quality=q,priorClock=ticks,version=VERSION,scenarios=ARMS,
             native=SEALED,checks=RUNS,exhibits=EXHIBITS,authority=False,realProfit=None,holdout=False))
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
