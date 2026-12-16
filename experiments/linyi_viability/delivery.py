"""Write-once local business evidence package. No raw source workbook is copied."""
import json
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from .archive import HERE,ROOT,OUT,STUDY,VERSION,DOC,CONTROL as PRIVATE,Run,read,digest,dump,canonical,walk,check,parent
from .audit import FROZEN
from .quality import EXHIBITS,files,links,TESTS,audit
from .inputs import SRC,REF
from .proof import INDEX,MECH
from .tables import CONTROL
from .web import TABLE,NAME
from .verify_delivery import inventory

ZIP="LoadAgent_临沂组车与加装_"+VERSION+".zip"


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
        for f in ("cash.py","verify_delivery.py","layer.py","obligation.py","crosscheck.py"):
            cp(home/"source"/HERE.relative_to(ROOT)/f,home/f)
        for f in ("sweep.py","verify_cash.py"):
            cp(home/"source/experiments/linyi_own"/f,home/f)
        cp(r.get(EXHIBITS["site"],"交付/"+NAME),home/NAME)
        check(links(home)==quality["links"],"report links")
        for k in ("quality.json","history.json",*(t+".log" for t in TESTS)):
            cp(r.get(q,k),rec/k)
        for k in ("profiles","orders","anchors","CONT_vehicles","CONT_economics","CONT_support","road_posthoc","pools","quotes"):
            cp(r.old("data/"+k+".json"),data/(k+".json"))
        cp(r.old("receipts/rate.json"),rec/"rate.json")
        for d in ("1","30"):
            cp(r.old(f"receipts/{d}/summary.json"),rec/f"previous/{d}/summary.json")
        for k in ("EXT","LOCAL"):
            cp(r.old("data/30/tickets/"+k+".json"),data/"history"/(k+".json"))
        cp(r.old("data/30/carrier/EXT.json"),data/"history/buses.json")
        cp(r.get(REF,"source/experiments/linyi_viability/design.json"),data/"design.json")
        for tag,keys in [(FROZEN["inputs"],["model"]),(SRC,["groups"]),(INDEX["screens"],["sufficient"]),
                         (MECH,["obligations","link_1","link_30"]),(TABLE,["feed"])]:
            for k in keys:
                cp(r.get(tag,k+".json"),data/(k+".json"))
        for tag,keys in [(REF,["lock"]),(SRC,["coverage"]),(FROZEN["inputs"],["windows"]),
              (INDEX["screens"],["geometry","ceilings"]),(MECH,["rights","sensitivity"]),
              (CONTROL,["comparison"]),(EXHIBITS["attribution"],["identity"]),(TABLE,["tablebook"]),
              (EXHIBITS["site"],["build"]),(EXHIBITS["browser"],["browser"])]:
            for k in keys:
                cp(r.get(tag,k+".json"),rec/(k+".json"))
        for key in read(rec/"ceilings.json")["windows"]:
            cp(r.get(INDEX["screens"],key+".json.gz"),data/"windows"/(key+".json.gz"))
        for key in read(rec/"tablebook.json")["files"]:
            cp(r.get(TABLE,"表格/"+key,"tables"),home/"tables"/key)
        for k in parent(EXHIBITS["browser"])[2]["private_hashes"]:
            if k.endswith(".png"):
                cp(r.get(EXHIBITS["browser"],k),home/"screens"/k)
        for day,run in FROZEN["native"].items():
            d="repeat1" if day=="repeat" else day
            r.note("Copying closed native record "+d)
            source=r.get(run,"engine.json","native")
            meta=read(source)
            cp(source,rec/d/"runner.json")
            dst=home/"AnyLogic"/d
            cp(r.get(run,meta["model"]),dst/"LinyiWarehouseDES.alp")
            for k in ("clock.json","result.json","engine.json","complete.txt"):
                cp(r.get(run,meta["run"]+"/"+k),dst/k)
            check(read(dst/"engine.json")==meta["evidence"],"engine output identity")
            if d=="repeat1":
                continue
            tag=INDEX["audit"][d]
            cp(r.get(tag,"summary.json"),rec/d/"summary.json")
            active=read(rec/d/"summary.json")
            for k in active["cases"]:
                cp(r.get(tag,f"usage/{k}.json"),rec/d/f"usage/{k}.json")
                for folder in ("tickets","carrier","own"):
                    path=folder+"/"+k+".json"
                    cp(r.get(tag,path,"audit"),data/d/path)
                if k in active["pairs"]:
                    cp(r.get(tag,"matches/"+k+".json"),data/d/"matches"/(k+".json"))
        dump(rec/"acceptance_scope.json",dict(quality=q,version=VERSION,arms=list(active["cases"]),
             native=FROZEN,checks=INDEX,exhibits=EXHIBITS,authority=False,realProfit=None,holdout=False))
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
