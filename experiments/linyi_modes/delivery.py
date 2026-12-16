"""Build an isolated, hash-checked private archive with executable checks, without raw workbooks."""
from __future__ import annotations
import hashlib
import json
import shutil
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from .archive import Run,ROOT,HERE,DOC,OUT,STUDY,VERSION,check,parent,read,digest,dump,walk
from .quality import ANNEX,WEB,PRODUCTS,NATIVE,CERT,TABLES,EXTRA,files,links
from .data import S,DAYS,LABELS,source,resources

ZIP_NAME="LoadAgent_临沂运输经营模式_"+VERSION+".zip"
PAGE="临沂运输经营模式.html"

def cp(src,tgt):
    tgt.parent.mkdir(parents=True,exist_ok=True)
    with src.open("rb") as f,tgt.open("xb") as g:
        shutil.copyfileobj(f,g,1024**2)
    check(digest(src)==digest(tgt),"copy mismatch "+tgt.name)
    return tgt

def build_archive(out,path):
    index=read(out/"sha256.json")
    check(index==walk(out,{"sha256.json"}),"stale index")
    index["sha256.json"]=digest(out/"sha256.json")
    with ZipFile(path,"x",ZIP_DEFLATED,compresslevel=5) as z:
        for key in sorted(index):
            z.write(out/key,key)
    # Reading every entry through EOF enforces the ZIP CRC in addition to SHA-256.
    with ZipFile(path,"r") as z:
        check(sorted(z.namelist())==sorted(index),"archive member set")
        for k,h in index.items():
            body=hashlib.sha256()
            with z.open(k) as f:
                for chunk in iter(lambda:f.read(1024**2),b""):
                    body.update(chunk)
            check(body.hexdigest()==h,"archive digest "+k)
    return len(index)

def records(r,quality,dst):
    rows=read(r.get(quality,"history.json"))
    rows=rows+[dict(run=quality,sha256=r.m["data_hash"][quality],status="SUCCESS")]
    for row in rows:
        tag=row["run"]
        p=OUT/tag
        m=read(r.pin("audit/"+tag,p/"manifest.json",row["sha256"],"trial receipt"))
        check(m["run_id"]==tag and m["status"]==row["status"] and m["algorithm_version"]==VERSION,"trial drift")
        cp(p/"manifest.json",dst/tag/"manifest.json")
        for k in ("config.json","progress.json"):
            cp(r.pin("audit/"+tag+"/"+k,p/k,m["outputs"][k],"registration"),dst/tag/k)
    return len(rows)

def collect(r,quality,out):
    ev=out/"evidence"
    d=out/"data"
    cases,_,_,_=resources(r)
    check(len(cases)==32,"case count")
    info=read(r.get(quality,"quality.json","quality"))
    check(info["technical"]=="PASS" and info["business"]=="NO_GO" and info["scenarios"]==32,"scope")
    # The documentation and both code versions must match what was tested.
    hashes=parent(quality,"quality")[2]["source_hashes"]
    for key,h in hashes.items():
        check(r.m["source_hashes"][key]==h,"untested change "+key)
    for key,h in r.m["source_hashes"].items():
        p=r.out/"source"/key
        check(digest(p)==h,"source snapshot")
        cp(p,out/"source"/key)
        if (ROOT/key).is_relative_to(DOC):
            cp(p,out/(ROOT/key).relative_to(DOC))
    for k in ("verify_modes.py","verify_delivery.py","verify_contract.py"):
        cp(out/"source"/HERE.relative_to(ROOT)/k,out/k)
    for k in ("initial.json","design.json","protocol.md","contract.md","planned.json"):
        f=STUDY/"inputs"/k
        cp(f if k=="planned.json" else r.pin("study/"+k,f,origin="study definition"),ev/"study"/k)
    check(links(out)==info["links"],"report links")
    r.note("Source and report hashes match the checked versions")
    for tag,items in [
            (ANNEX["scope"],["contract_scope.json"]),(ANNEX["annex"],["annex.json"]),
            (S["grounds"],["evidence.json","link.json"]),(S["inputs"],["design.json"]),
            (S["accounts"],["summary.json"]),(S["certify"],["supplement.json"]),
            (S["risk"],["risk.json"]),(EXTRA["exposure"],["exposure.json"]),
            (EXTRA["rights"],["rights.json"]),(PRODUCTS["cutoff"],["asof.json"]),
            (TABLES,["table_counts.json"]),(PRODUCTS["charts"],["charts.json"]),
            (WEB["feed"],["receipt.json"]),(WEB["site"],["build.json"]),
            (WEB["browser"],["browser.json"]),(quality,["history.json","quality.json","prior.log","modes.log"])]:
        for k in items:
            cp(r.get(tag,k),ev/k)
    for p in (out/"figures").glob("*.svg"):
        key="figures/"+p.stem+".png"
        tag=ANNEX["annex"] if int(p.stem[:2])>=7 else PRODUCTS["charts"]
        cp(r.get(tag,key),out/key)
    for key in parent(TABLES,"tables")[2]["private_hashes"]:
        check(key.startswith("tables/") and key.endswith(".csv"),"controlled table")
        cp(r.get(TABLES,key),out/key)
    check(len(list((out/"tables").glob("*.csv")))==12,"table count")
    page=cp(r.get(WEB["site"],"交付/"+PAGE),out/PAGE)
    check(digest(page)==read(ev/"browser.json")["fileHash"],"browser page mismatch")
    for k in ("overview","mobile","replay","timeouts","pricing","evidence","contract_mobile"):
        cp(r.get(WEB["browser"],k+".png"),out/"screens"/(k+".png"))
    for k in ("anchors.json",):
        cp(r.get(S["grounds"],k),d/k)
    for k in ["pools.json",*[f"model{x}.json" for x in DAYS]]:
        cp(r.get(S["inputs"],k),d/k)
    for label in LABELS:
        for k in ("orders","buses","groups"):
            file=f"{k}/{label}.json"
            cp(r.get(source(label),file),d/file)
    for day in DAYS:
        for k,mode in ((f"geometry/{day}_R.json","accounts"),(f"misses/{day}_A.json","certify"),
                       (f"bounds/{day}_C4E.json","certify")):
            cp(r.get(S[mode],k),d/k)
        f=f"{day}_points.json"
        cp(r.get(PRODUCTS["cutoff"],f),d/"points"/f)
        for k,tag in (("contracts",EXTRA["exposure"]),("quota",EXTRA["rights"])):
            for arm in ("C4E","C4I"):
                file=f"{k}/{day}_{arm}.json"
                cp(r.get(tag,file),d/file)
    for k in parent(S["risk"],"risk")[2]["private_hashes"]:
        check(k.startswith("price/") and k.endswith(".json"),"price")
        cp(r.get(S["risk"],k),d/k)
    for k in ("profiles","orders","CONT_vehicles","CONT_economics","road_posthoc","CONT_dataset","CONT_support"):
        cp(r.frozen("统一实验数据集/"+k+".json"),d/(k+".json"))
    for k in ("history","rates","revenue"):
        cp(r.frozen("经营证据/来源/"+k+".json"),ev/"upstream"/(k+".json"))
    cp(r.frozen("经营证据/D2/summary.json"),ev/"upstream/D2/summary.json")
    for day in DAYS:
        for arm in ("EXT","ID"):
            k=f"D2/{day}_{arm}.json"
            cp(r.frozen("统一实验数据集/"+k),d/"upstream"/k)
        for k in ("engine.json","clock.json","result.json"):
            cp(r.frozen(f"经营证据/原生运行/D2_{day}天/"+k),d/"upstream/D2"/str(day)/k)
    for kind,tags in (("fixed",NATIVE),("C4",CERT)):
        for name,tag in tags.items():
            dst=out/"AnyLogic"/kind/("repeat1" if name=="repeat" else name)
            compare=read(cp(r.get(tag,"compare.json","native" if kind=="fixed" else "witness"),dst/"compare.json"))
            cp(r.get(tag,compare["file"]),dst/"LinyiWarehouseDES.alp")
            for k in ("engine.json","result.json","clock.json","complete.txt"):
                cp(r.get(tag,compare["run"]+"/"+k),dst/k)
    count=records(r,quality,out/"receipts")
    dump(out/"sha256.json",walk(out))
    return count

def run(quality):
    with Run("package","delivery "+quality,files(),quality=quality,
             scope="local only, no identifiable enterprise workbooks",study=STUDY.name) as r:
        out=r.private/"交付"
        receipts=collect(r,quality,out)
        r.note("Recomputing all cases with the three standalone verifiers")
        log=r.private/"verify.log"
        with log.open("xb") as stream:
            subprocess.run([sys.executable,"-I","-B","-X","utf8","-c",
                "import runpy,sys;sys.path.insert(0,'.');runpy.run_path('verify_delivery.py',run_name='__main__')"],
                cwd=out,stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=360)
        result=json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
        check(result["technical"]=="PASS" and result["business"]=="NO_GO" and result["cases"]==32 and result["contractScopes"]==96,"validation")
        r.note("Standalone reconciliation passed. Checking every ZIP member")
        archive=r.private/ZIP_NAME
        n=build_archive(out,archive)
        dump(r.out/"package.json",dict(version=VERSION,quality=quality,zip=ZIP_NAME,files=n,
            bytes=archive.stat().st_size,sha256=digest(archive),index=digest(out/"sha256.json"),
            receipts=receipts,checked=result,offline=digest(out/PAGE),private=True,production=False,optimization=False))
        r.note(f"Sealed {n} members, {archive.stat().st_size} bytes")

if __name__=="__main__":
    run(sys.argv[1])
