"""Assemble a private, offline HTML in a new controlled directory; no deployment or network."""
import gzip
import json
import shutil
import subprocess
from . import clearance
from .batch import ROOT, HERE, AUTO, Trial, read, check, dump, digest

SELECT=HERE/"selection.json"


def bundle(t,runs):
    t.m["stage"]="model and evidence readback"
    _,native_dir,record=t.upstream(runs["whole"])
    native=native_dir/record["native"]
    native_output=t.pin("whole_result",native/"result.json",record["private_hashes"][record["native"]+"/result.json"])
    engine=read(t.pin("engine",native/"engine.json",record["private_hashes"][record["native"]+"/engine.json"]))
    check(engine["result_sha256"]==digest(native_output) and record["parent_run"]==runs["prepared"],"unsealed ledger")
    prepared,inputs,_=t.upstream(runs["prepared"],["summary.json","config.json","payload.json","money.json","roads.json"])
    reports,verified,ver_manifest=t.upstream(runs["verified"],["summary.json","verification.json","accounting.json"])
    check(read(reports/"summary.json")["source"]==record["run_id"],"verification archive")
    extra,entries,ex=t.upstream(t.cfg["exposure"],["exposure.json","access.json","position_terms.json"])
    check(ex["native_parent"]==record["run_id"] and ex["validation"]==ver_manifest["run_id"],"exposure archive")
    impact=read(extra/"exposure.json")
    gaps=read(extra/"access.json")
    terms=read(entries/"position_terms.json")
    for label,ledger in terms.items():
        ledger["access"]={item["unit"]:item for item in ledger["access"]}
        check(len(ledger["access"])==gaps[label]["units"] and gaps[label]["status"]=="PASS","clearance detail")
    check(read(SELECT)==runs and read(prepared/"config.json")==read(HERE/"scenario.json"),"effective configuration")
    teach,_,tlog=t.upstream(runs["teaching"],["app/设备交接三维联调.html","app/teaching-checks.json"])
    dock,_,_=t.upstream(runs["dock"],["cycles/native_traces.jsonl","summary.json"])
    cycle=read(dock/"summary.json")
    with (dock/"cycles/native_traces.jsonl").open(encoding="utf-8") as f:
        revised=[z for z in map(json.loads,f) if z["sample"]["group"]=="revised"]
    check(cycle["revisedPassed"]==len(revised)==14 and
          cycle["loadS"]==read(prepared/"config.json")["params"]["palletLoadS"],"dock trajectories")
    audit,_,prior=t.upstream(runs["native"])
    f=prior["native"]+"/NORMAL.json"
    sample=read(t.pin("native_feeder",audit/f,prior["outputs"][f],"PLE teaching feeder motions"))
    fill=next(v for v in sample["ops"] if v[1]=="SUPPLY")
    rail=[v for v in sample["legs"] if v[0] in ("MAG1","SPLIT") and fill[2]<=v[1]<v[2]<=fill[3]]
    roller=next(v for v in sample["drives"] if v[10]=="MAG1" and v[9]=="MAG_ADVANCE")
    last=next(v for v in sample["legs"] if v[9]=="SPLIT_LAST")
    check(fill[3]-fill[2]==14 and len(rail)==6 and last[2]-last[1]==21,"magazine stage")
    feeder=dict(fill=fill,rail=rail,roller=roller,last=last)
    _,c,_=t.upstream(runs["cap"],["cap/clearance_probe.json"])
    _,r,rm=t.upstream(runs["relay"],["relay/native_traces.jsonl.gz"])
    gauges=read(c/"cap/clearance_probe.json")
    check(gauges["passed"]==gauges["case_count"]==37 and tlog["native_parent"]==runs["native"],"motor proofs")
    check(gauges["sha256"]["native_traces.jsonl.gz"]==rm["private_hashes"]["relay/native_traces.jsonl.gz"],"relay proof")
    scene=read(t.pin("synthetic_scene",AUTO/"scene.json",origin="teaching gauges"))
    building=clearance.assets(scene,True)
    from hashlib import sha256
    check(sha256(json.dumps(building,separators=(",",":")).encode()).hexdigest()==
        gauges["teaching_assets_sha256"]["high_detail"],"scene identity")
    with gzip.open(r/"relay/native_traces.jsonl.gz","rt",encoding="utf-8") as f:
        traces=[json.loads(x) for x in f]
    config=read(HERE/"scenario.json")
    data=read(inputs/"payload.json")
    for bill in data["tickets"]:
        for u in bill["units"]:
            if u["carrier"]=="PALLET":
                sample=traces[u["gauge"]-1]
                lot=sample["sample"]["lot"]
                check(lot["article"]==u["articleMm"] and lot["pieces"]==u["pieces"],"gauge identity")
                for op in sample["ops"]:
                    if op[0]==lot["id"] and op[1]!="REGISTER":
                        check(u["times"][op[1]]==op[3]-op[2],"stage clock")
    from . import carriers
    specs=dict(carriers.CONFIG,end_clearance_mm=data["params"]["truck"]["endMm"])
    body=dict(model=data,runs=read(native_output),accounts=read(verified/"accounting.json"),fees=read(inputs/"money.json"),
              roads=read(inputs/"roads.json"),specs=specs,prices=config["costs"],
              proof=dict(run=record["run_id"],verify=ver_manifest["run_id"],result=digest(native_output),ticks=engine["ticks"]),
              raw=read(prepared/"summary.json"),scene=scene,building=building,traces=traces,dock=revised,feeder=feeder,
              exposure=impact,terms=terms,access=gaps,
              pairing=read(reports/"summary.json")["pairs"],confirm=read(reports/"verification.json"))
    dump(t.private/"replay.json",body,True)
    t.m["stage"]="TypeScript project type check and standalone Vite build"
    with (t.private/"build.log").open("xb") as f:
        for cmd in (["node","node_modules/typescript/bin/tsc","--noEmit","--project","tsconfig.json","--pretty","false"],
                    ["node",str(HERE/"warehouse.mjs"),str(t.private/"replay.json"),str(t.private/"app")]):
            subprocess.run(cmd,check=True,cwd=ROOT,stdout=f,stderr=f,timeout=140)
    local=t.private/"app"
    report=read(local/"build.json")
    check(report["content_sha256"]==digest(t.private/"replay.json") and report["sha256"]==digest(local/"临沂整仓仿真.html"),
          "HTML package readback")
    shutil.copyfile(teach/"app/设备交接三维联调.html",local/"设备交接三维联调.html")
    check(digest(local/"设备交接三维联调.html")==tlog["outputs"]["app/设备交接三维联调.html"],"companion file")
    dump(t.out/"build.json",report)
    t.m["environment"].update(node=report["node"],vite=report["vite"])
    t.m.update(native_parent=record["run_id"],independent_validation=ver_manifest["run_id"])
    print(report["sha256"], report["bytes"],flush=True)


if __name__=="__main__":
    refs=read(SELECT)
    files=[f for folder in ("src/linyiWarehouse","src/linyiAutomation") for f in (ROOT/folder).rglob("*") if f.is_file()]
    files+=[ROOT/f for f in ("src/centre3d/contactShadow.ts","src/vite-env.d.ts","tsconfig.json","package.json","package-lock.json")]
    files+=[HERE/f for f in ("publish_local.py","selection.json","scenario.json","warehouse.mjs","teaching-source.mjs",
                "precision.py","PrecisionTrace.java.txt","chain.py","clearance.py","carriers.py","carriers.json")]
    files+=[HERE.parent/"linyi_v21"/f for f in ("resources.py","cargo.py")]
    with Trial("offline","publish_local",dict(selection=refs,fleet="9.6米",seeds=[101,202,303],
               exposure="RUN_20261215_091229_exposure"),files) as t:
        bundle(t,refs)
