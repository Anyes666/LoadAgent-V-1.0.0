"""Post hoc placement witnesses on frozen unresolved paths, without new online trials."""
import argparse
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
import platform
import shutil
import subprocess
from time import monotonic,monotonic_ns
import traceback

import ortools

from experiments.linyi_public_fifo.run import git,now,files,write
from experiments.linyi_public_fifo.inputs import ROOT,read,digest,require
from experiments.linyi_frontier import run as offline
from . import slicing,corner,projection,certify

BASE=ROOT/"artifacts"/"linyi_tiling"
HERE=Path(__file__).resolve().parent
CONFIG="bec4921bf3ca91c3b4063cb1861f478b0401ff5a37d4543dba53b29db7461c2b"
CMD="python -B -X utf8 -m experiments.linyi_tiling.run"


def sources():
    src=offline.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",HERE/"Corner.java",
              *(ROOT/"tests").glob("test_linyi_tiling*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],"protocol")
    parent=offline.BASE/cfg["parent"]
    require(digest(parent/"manifest.json")==cfg["parent_sha256"] and
            digest(ROOT/cfg["selection"])==cfg["selection_sha256"],"parent data")
    m=offline.recorded(cfg["parent"])
    src=offline.pin()
    ident=offline.check_identifiers(src)
    require(m["data_hash"]==ident,"clock or source")
    selected,before=certify.rebuild_selection(parent,src)
    frozen=read(ROOT/cfg["selection"])
    require(len(selected)==cfg["expected"] and selected==frozen and list(selected)==list(frozen) and
            len({x["file"] for x in selected.values()})==cfg["affected"] and
            len(before)==40 and len(src[1])==80,"unsupported selection")
    require(offline.estimates(before)==read(parent/"summary.json")["overall"],"parent statistics")
    return cfg,parent,src,ident,selected,before


def recorded(key):
    require(Path(key).name==key and key.startswith("RUN_") and (BASE/key).resolve().parent==BASE.resolve(),
            "unsafe identifier")
    out=BASE/key
    m=read(out/"manifest.json")
    require(m["run_id"]==key and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["config_hash"]==CONFIG and m["source_hashes"]==files(out/"source")==sources()
            and m["outputs"]==offline.outputs(out),"unverified batch")
    return m


def methods(cfg,record):
    valid=["slicing","corner"]
    if all(record[k]["placement"] is None for k in valid):
        valid.append("corner_extra")
        if record["corner_extra"]["placement"] is None:
            valid.append("projection")
    return valid


def search(cfg,features,worker):
    pieces=features["columns"]
    results={}

    def attempt(tag,fn,budget):
        start=monotonic_ns()
        placement,stats=fn(pieces,length=60,width=25,limit=budget,seed=cfg["seed"])
        results[tag]=dict(stats=stats,ns=monotonic_ns()-start,
                          placement=[list(p) for p in placement] if placement is not None else None)

    attempt("slicing",slicing.solve,cfg["initial"])
    attempt("corner",worker.solve,cfg["initial"])
    if not any(v["placement"] is not None for v in results.values()):
        attempt("corner_extra",worker.solve,cfg["extra"])
        if results["corner_extra"]["placement"] is None:
            start=monotonic_ns()
            stats=projection.check(pieces,length=60,width=25,limit=cfg["projection"],seed=cfg["seed"])
            results["projection"]=dict(stats=stats,ns=monotonic_ns()-start,placement=None)
    return results


def checked(cfg,name,features,lib,record):
    require(list(record)==methods(cfg,record) and tuple(lib.case.vehicle[:2])==(60,25),"methods or floor")
    used=None
    first=None
    for k,q in record.items():
        stats=q["stats"]
        require(type(q["ns"]) is int and q["ns"]>=0 and stats["seed"]==cfg["seed"],"cost or seed")
        coords=q["placement"]
        if k=="projection":
            require(coords is None and stats["limit"]==cfg["projection"] and
                    stats["status"] in ("INFEASIBLE","UNKNOWN") and stats["version"]==projection.VERSION,
                    "projected rule")
            continue
        cap=cfg["extra" if k=="corner_extra" else "initial"]
        require(stats["version"]==(slicing.VERSION if k=="slicing" else corner.VERSION)
                and stats["limit"]==cap and 0<=stats["nodes"]<=cap and
                stats["status"]==("UNKNOWN" if coords is None else "FEASIBLE"),"unjustified placement claim")
        if k=="slicing":
            require(0<=stats["candidates"]<=stats["candidate_limit"]==32*cap,"slicing operations")
        if coords is not None:
            layout=certify.restore(lib,features["group"],features["columns"],coords)
            if first is None:
                first=layout
                used=k
    return dict(key=name,**features,used=used,layout=first,record=record)


def untimed(record):
    return {k:(x["stats"],x["placement"]) for k,x in record.items()}


def validate_or_write(path,record,verify):
    if verify:
        require(read(path)==record,"reconstruction differs: "+path.name)
    else:
        write(path,record)


def generate(out,pinned,log,verify=False,repeat=False):
    cfg,parent,src,ident,selected,before=pinned
    require(verify or not repeat,"repeat only during verification")
    if not verify:
        for d in ("files","placements"):
            (out/d).mkdir()
    validate_or_write(out/"selection.json",selected,verify)
    failed=offline.extract_failures(src)
    require(failed==read(parent/"failed.json") and set(failed)|set(before)==set(src[1]) and
            set(failed).isdisjoint(before),"incomplete panel")
    validate_or_write(out/"failed.json",failed,verify)
    start=monotonic()
    proofs={}
    stage_counts=Counter()
    with (corner.Runner() if not verify or repeat else nullcontext()) as worker:
        for index,(name,entry) in enumerate(selected.items(),1):
            if not verify and monotonic()-start>=cfg["total_seconds"]:
                raise TimeoutError("overall stage limit")
            case=src[1][entry["file"]+"A"][0]
            path=out/"placements"/(name+".json")
            record=read(path)["record"] if verify else search(cfg,entry,worker)
            result=checked(cfg,name,entry,certify.Library(case),record)
            if repeat:
                require(untimed(record)==untimed(search(cfg,entry,worker)),"search did not reproduce")
            validate_or_write(path,result,verify)
            proofs[name]=result
            for alg,q in record.items():
                stage_counts[alg+"_"+q["stats"]["status"]]+=1
            succeeded=[k for k,v in record.items() if v["placement"] is not None]
            log(f"{index}/{len(selected)} {name} placements={succeeded}")
    after=before.copy()
    selection=sorted({k["file"] for k in proofs.values()})
    for f in selection:
        here={name:v for name,v in proofs.items() if v["file"]==f}
        updated=certify.refine_file(parent,src,f,here,before)
        validate_or_write(out/"files"/(f+".json"),updated,verify)
        after.update(updated["results"])
        log("Updated bounds "+f)
    require(set(after)==set(before) and all(after[k]==before[k] for k in before if k[:-1] not in selection),
            "unchanged sources")
    pending=[]
    for key,item in after.items():
        for mode,p in item["scenarios"].items():
            if not p["both_proved"]:
                pending.append(dict(combination=key,mode=mode,missing=p["lower"]["missing"],
                               still_trips=not p["trips_proved"]))
    validate_or_write(out/"remaining.json",pending,verify)
    summary=dict(total=len(selected),sources=selection,stages=dict(stage_counts),
                 witnessed=sum(p["used"] is not None for p in proofs.values()),
                 methods=dict(Counter(p["used"] or "OPEN" for p in proofs.values())),
                 both_initial=sum(all(p["record"][a]["placement"] is not None for a in ("slicing","corner"))
                                  for p in proofs.values()),prior_failed=len(failed),new_legacy_checks=0,
                 previous=offline.estimates(before),overall=offline.estimates(after),
                 by_profile={k:offline.estimates({key:v for key,v in after.items() if key.endswith(k)}) for k in ("A","B")})
    validate_or_write(out/"summary.json",summary,verify)
    return summary


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verify")
    cli.add_argument("--repeat-search",action="store_true")
    args=cli.parse_args()
    require(not args.repeat_search or args.verify,"repeat requires --verify")
    if args.verify:
        m=recorded(args.verify)
        pinned=inputs()
        require(m["data_hash"]==pinned[3],"inputs differ")
        stats=generate(BASE/args.verify,pinned,print,True,args.repeat_search)
        require(m["witnessed"]==stats["witnessed"],"count")
        print("All selection, placements and schedule values match. Repeated search:",args.repeat_search)
        return
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_tiling")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode="posthoc_evidence",status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD,cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],
           strategy_id="AUDIT_WITNESS",strategy_version=cfg["version"],random_seed=cfg["seed"],
           environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version(),
                            ortools=ortools.__version__),
           business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1, offline only",supply="original K",
           privacy="no registration times or absolute per-ticket delays",data_hash={},deployment=False,
           business_accepted=False)
    write(out/"manifest.json",m)

    def log(line):
        with (out/"run.log").open("a",encoding="utf8") as handle:
            print(now().isoformat(),line,file=handle)
        print(line,flush=True)

    try:
        for p in m["source_hashes"]:
            target=out/"source"/p
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/p,target)
        require(files(out/"source")==m["source_hashes"],"source snapshot changed")
        for program in ("java","javac"):
            m["environment"][program]=subprocess.check_output([program,"-version"],stderr=subprocess.STDOUT,
                                                             encoding="utf8").splitlines()[0]
        m["stage"]="input"
        pinned=inputs()
        m["data_hash"]=pinned[3]
        m["clock"]=pinned[2][2]
        m["stage"]="placement"
        write(out/"manifest.json",m,"w")
        result=generate(out,pinned,log)
        require(sources()==m["source_hashes"] and inputs()[3]==m["data_hash"],"source or input changed")
        m.update(witnessed=result["witnessed"],status="SUCCESS",verified=True,exit_code=0,stage="complete")
        log("Independent coordinate and schedule checks passed")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",verified=False,exit_code=1)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
