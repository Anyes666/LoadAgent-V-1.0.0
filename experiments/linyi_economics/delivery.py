"""Write-once local business evidence package. No raw source workbook is copied."""
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from .archive import HERE,ROOT,OUT,STUDY,VERSION,DOC,CONTROL as PRIVATE,Run,read,digest,dump,walk,check,parent
from .ingest import dataset
from .quality import EXHIBITS,files,links,TESTS,audit
from .tables import AUDIT
from .receipts import PINS,SHEETS
from .web import TABLE,NAME,feed
from .verify_delivery import inventory

ZIP="LoadAgent_临沂货源与整车委托分界_"+VERSION+".zip"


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
        cp(home/"source"/HERE.relative_to(ROOT)/"verify_delivery.py",home/"verify_delivery.py")
        cp(r.get(EXHIBITS["site"],"交付/"+NAME,"site"),home/NAME)
        check(links(home)==quality["links"],"portable links")
        for k in ("quality.json","history.json",*(t+".log" for t in TESTS)):
            cp(r.get(q,k),rec/k)
        r.note("Copying only anonymized development inputs and accounting evidence")
        paths=dataset(r,True)
        for k in ("model","profiles","groups","anchors","CONT_vehicles","rate","coverage",
                  "ceilings","history/EXT","history/LOCAL","history/buses"):
            cp(paths[k],data/(k+".json"))
        cp(paths["local_buses"],data/"history/local_buses.json")
        cp(paths["previous/30/summary"],data/"previous.json")
        fees=read(paths["fees"])
        fields=("合计运费","净运费","单票毛利","结算干线费","现返","欠返","送货费","结算外转费")
        dump(data/"fees.json",{k:{field:d[field] for field in fields} for k,d in fees.items()},True)
        dump(data/"packing.json",read(r.old("data/CONT_economics.json"))["packing_fen_per_unit"])
        cp(r.get(PINS["evidence"][0],"labels.json"),data/"labels.json")
        cp(r.private_file(PINS["lots"][0],"lots.json","lots"),data/"lots.json")
        cp(r.get(PINS["point"][0],"checks.json"),data/"checks.json")
        cp(feed(r),data/"feed.json")
        for key,mode in SHEETS.items():
            cp(r.get(PINS[mode][0],key+".json",mode),rec/(key+".json"))
        for tag,key in ((PINS["repro"][0],"reproduced"),(PINS["register"][0],"lock"),
                   (EXHIBITS["site"],"build"),(EXHIBITS["browser"],"browser"),
                   (EXHIBITS["figures"],"figures"),(TABLE,"tablebook"),(AUDIT,"audit")):
            cp(r.get(tag,key+".json"),rec/(key+".json"))
        for name in read(rec/"tablebook.json")["files"]:
            cp(r.get(TABLE,"tables/"+name,"tables"),home/"tables"/name)
        for w in (1366,390):
            for idx in range(4):
                k=f"screen-{w}-{idx}.png"
                cp(r.get(EXHIBITS["browser"],k),rec/"screens"/k)
        dump(rec/"acceptance_scope.json",dict(quality=q,version=VERSION,studies=PINS,exhibits=EXHIBITS,
                 rights=None,realProfit=None,holdout=False,release=False,feeFields=fields,
                 inputs="Existing anonymous development data, previous snapshots, no source Excel"))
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
