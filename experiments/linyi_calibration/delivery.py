"""Assemble private deliverables after checking the experiment graph and regression receipts."""
import re
from shutil import copyfile
import sys
from urllib.parse import unquote
from .archive import Run,check,read,digest,dump,walk,parent,ROOT,HERE,DOC,UI
from . import verify_delivery as verify
from .web import NAME
from .evidence import DATA

INDEX=read(HERE/"release.json")
DATASET="统一实验数据集"
EVIDENCE="经营证据"
PACKAGE="交付"

def cp(file,new):
    check(file.is_file() and not new.exists() and not file.is_symlink(),"missing, duplicate or link")
    new.parent.mkdir(exist_ok=True,parents=True)
    copyfile(file,new)
    check(digest(new)==digest(file),"copied file digest mismatch")


def local_links(docs):
    n=0
    for p in docs.rglob("*.md"):
        for link in re.findall(r"!?\[[^\]\n]*\]\(([^)\n]*)\)",p.read_text(encoding="utf8")):
            if link.startswith(("https://","#")):
                continue
            resolved=(p.parent/unquote(link.split("#",1)[0].strip("<>"))).resolve()
            check(resolved.is_relative_to(docs.resolve()) and resolved.is_file(),"link "+link)
            n+=1
    return n


def batch_files(run,idx,quality):
    ids=[v for k,v in idx.items() if k not in ("F","B3","DS")]+idx["DS"]+[quality]
    check(len(set(ids))==len(ids),"duplicate lineage")
    refs={}
    for name in ids:
        p,v,m=parent(name,verify=True)
        run.pin(name,p/"manifest.json",origin="verified calibration parent")
        refs[name]=(p,v,m)
    # If a source refers to another included run, its manifest digest must match too.
    for _,_,m in refs.values():
        for link,h in m["data_hash"].items():
            if link in refs:
                check(h==digest(refs[link][0]/"manifest.json"),"manifest chain")
    return refs


def assemble(quality):
    ix=INDEX
    tests=sorted((ROOT/"tests").glob("test_linyi_calibration_*.py"))
    docs=[p for p in DOC.rglob("*") if p.is_file() and p.suffix in (".md",".svg")]
    files=[*HERE.glob("*.*"),*UI.glob("*.*"),*tests,ROOT/"package.json",ROOT/"package-lock.json",
           ROOT/"tsconfig.json"]
    with Run("package","delivery "+quality,[*docs,*files],release=ix,quality=quality,
             classification="CONTROLLED DERIVATIVES",approval="NO_GO") as r:
        root=r.private/PACKAGE
        data=root/DATASET
        ev=root/EVIDENCE
        r.note("Verify source snapshots, events, tested UI and simulation files")
        refs=batch_files(r,ix,quality)
        def ref(k):
            return refs[ix[k]]
        p,source,m=r.anchor(ix["F"],["orders.json","road_posthoc.json","lineage.json","vehicles.json",
                               "economics.json","support.json","dataset.json"])
        check(ix["F"]==DATA,"frozen source")
        prev,_,_=r.anchor(ix["B3"],["summary.json"])
        for name in ("orders.json","road_posthoc.json"):
            cp(source/name,data/name)
        for name in ("lineage.json","vehicles.json","economics.json","support.json","dataset.json"):
            cp(p/name,data/("CONT_"+name))
        cp(prev/"summary.json",ev/"前版"/"B0-B3.json")
        q,v,qm=refs[quality]
        checks=read(q/"checks.json")
        check(not checks["tests"]["skipped"] and checks["tests"]["exit"]==checks["types"]["exit"]==0 and
              checks["tests"]["passed"]>0 and qm["data_hash"][ix["BWF"]]==digest(ref("BWF")[0]/"manifest.json")
              and qm["data_hash"][ix["FWS"]]==digest(ref("FWS")[0]/"manifest.json"),"quality proof")
        for f in files:
            k=f.relative_to(ROOT).as_posix()
            if f.suffix in {".py",".ts",".tsx",".css",".txt"}:
                check(qm["source_hashes"].get(k)==digest(f),"source changed after quality "+k)
            cp(f,root/"源码"/k)
        for f in docs:
            cp(f,root/"研究文档"/f.relative_to(DOC))
        links=local_links(root/"研究文档")
        check(links>=8 and len(list((root/"研究文档/figures").glob("*.svg")))==4,"documentation")
        r.note("Create one controlled copy. Exclude raw records and private join tables")
        for k,subdir,names in [
            ("EV","来源",["history","rates","revenue","triage","direct","prior"]),
            ("REV","旧队列",["summary"]),("RQ","队列修正",["summary"]),("IN2","旧队列",["capacity"]),
            ("LOT","D1",["capacity","ceiling"]),("VA","D1",["summary"]),
            ("PE","D1",["details","guard","repeat"]),("PAIR","D1",["proof"]),("CC","D1",["crosscheck"]),
            ("SUP","D1",["supply"]),("IV","D1",["intervals"]),
            ("SC","D2",["screen","ceilings","pack","windows"]),("GM","D2",["geometry"]),
            ("CF","D2",["summary","sides","details","proof","repeat"]),
            ("RE","D2",["relaxation"]),("PRS","D2",["pressure"]),("ROLL","D3",["rolling"]),
            ("FWS","检查",["build"]),("BWF","检查",["browser"]),("FR","检查",["replay"]),
            ("TB","检查",["tables"]),("FIG","检查",["figures"])]:
            for name in names:
                cp(ref(k)[0]/(name+".json"),ev/subdir/(name+".json"))
        for name in ("tests.log","types.log"):
            cp(v/name,ev/"检查"/name)
        cp(q/"checks.json",ev/"检查"/"checks.json")
        for k in ("profiles.json","model.json","variants.json"):
            cp(ref("SC")[1]/k,data/k)
        for folder in ref("TB")[:2]:
            for f in folder.glob("*.csv"):
                cp(f,data/f.name)
        for name in read(ref("FIG")[0]/"figures.json"):
            check(digest(ref("FIG")[0]/(name+".svg"))==digest(DOC/"figures"/(name+".svg")),"diagram drift")
            cp(ref("FIG")[0]/(name+".png"),root/"研究文档/figures"/(name+".png"))
        audits=read(ref("CF")[0]/"summary.json")["cases"]
        for key,x in audits.items():
            check(x["gates"]["verdict"]=="NO_GO" and x["own"]==0 and x["n"]==x["bought"] and
                  x["native"] in ix["DS"],"gate or origin")
            for f in (key+".json","windows_"+key+".json"):
                cp(ref("CF")[1]/f,data/"D2"/f)
        for key in read(ref("VA")[0]/"summary.json")["cases"]:
            cp(ref("VA")[1]/(key+".json"),data/"D1_仅供反例"/(key+".json"))
        for run in ix["DS"]+[ix["D1"]]:
            p0,v0,m0=refs[run]
            engine=read(p0/"engine.json")
            days=engine["days"]
            prefix=("D1_反例" if run==ix["D1"] else "D2_首日重放" if run==ix["DS"][-1] else "D2")
            name=prefix+"_"+str(days)+"天"
            if run!=ix["DS"][-1]:
                cp(v0/engine["model"],root/"AnyLogic"/name/"LinyiWarehouseDES.alp")
            for file in ("result.json","clock.json","engine.json"):
                cp(v0/engine["run"]/file,ev/"原生运行"/name/file)
            if run in ix["DS"]:
                check(engine["inputs"]==ix["SC"] and engine["evidence"]["experiment"]=="Audit" and
                     all(digest(ev/"原生运行"/name/(k+".json"))==engine["evidence"][k+"_sha256"]
                         for k in ("clock","result")),"AnyLogic receipt")
        cp(ref("FWS")[1]/"交付"/NAME,root/NAME)
        check(read(ref("BWF")[0]/"browser.json")["sha256"]==digest(root/NAME),"different application")
        for f in sorted(ref("BWF")[1].glob("*.png")):
            cp(f,root/"操作截图"/f.name)
        cp(HERE/"verify_delivery.py",root/"verify_delivery.py")
        inputs={name:dict(command=m0["command"],status=m0["status"],source=m0["source_hashes"],
                     inputs=m0["data_hash"],git=m0["git_commit"],version=m0["environment"],
                     manifest=digest(p0/"manifest.json"))
                for name,(p0,_,m0) in refs.items()}
        dump(ev/"检查"/"运行索引.json",inputs)
        cp(HERE/"start.md",root/"先读我.md")
        r.note("Reprice invoice rows, reconstruct midnight stocks and verify file hashes")
        files=walk(root)
        check(len(list(data.glob("*.csv")))==7 and
              not any(k.endswith(("row_index.json","keys.json",".xlsx",".xls",".db",".sqlite",".log.bak"))
                      for k in files),"private exclusions")
        dump(root/"sha256.json",files)
        receipt=verify.verify(root)
        dump(r.out/"package.json",dict(**receipt,links=links,tables=7,documentCount=len(docs),
                releasedToPublic=False,quality=quality,site=ix["FWS"],browser=ix["BWF"],
                index=digest(root/"sha256.json"),inputs=len(refs)))
        r.note("Verified, business NO_GO")
if __name__=="__main__":
    assemble(sys.argv[1])
