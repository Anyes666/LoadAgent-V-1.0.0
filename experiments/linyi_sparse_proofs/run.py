"""Post hoc coordinate validation for the locked area routes and strict wait opportunities."""
import argparse
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from time import monotonic
import gc
import platform
import shutil
import subprocess
import traceback

from experiments.linyi_public_fifo.run import write,now,git,files
from experiments.linyi_public_fifo.inputs import read,digest,require,ROOT
from experiments.linyi_frontier import run as offline
from experiments.linyi_tiling import run as tiling,corner
from experiments.linyi_service_margin import run as margin,threshold
from . import selection,opportunities

BASE=ROOT/"artifacts"/"linyi_sparse_proofs"
HERE=Path(__file__).resolve().parent
CONFIG="70bc39fe8aa032c1104ec98c12d265f424237983aa1eacfb0dde6b89a10cc2de"
CMD="python -B -X utf8 -m experiments.linyi_sparse_proofs.run"


def sources():
    src=margin.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_sparse_proofs*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],
            "protocol")
    parent=margin.BASE/cfg["parent"]
    require(digest(parent/"manifest.json")==cfg["parent_sha256"],"parent")
    m=margin.recorded(cfg["parent"])
    _,post,original,src,ident,expected=margin.inputs()
    require(m["data_hash"]==ident,"source changed")
    return cfg,parent,post,original,src,ident,expected


def recorded(name):
    require(Path(name).name==name and name.startswith("RUN_") and (BASE/name).resolve().parent==BASE.resolve(),
            "batch identifier")
    out=BASE/name
    m=read(out/"manifest.json")
    require(m["run_id"]==name and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["config_hash"]==CONFIG and m["source_hashes"]==files(out/"source")==sources()
            and m["outputs"]==offline.outputs(out),"changed batch")
    return m


def summarize(data,clock):
    attempts=Counter()
    hits=Counter()
    known=trips=unique=old=0
    classes=Counter()
    events=[]
    gains=0
    met=[]
    for f,v in sorted(data.items()):
        attempts.update(v["attempts"].values())
        unique+=len(v["all_lists"])
        old+=v["reuse"]
        for k,modes in v["routes"].items():
            for mode,r in modes.items():
                trips+=r["trips"]
                hits[mode]+=int(r["verified"])
                known+=r["trips"]-len(r["missing"])
        for k,r in v["decisions"].items():
            gains+=r["saved_s"]
            for e in r["waits"]:
                classes[e["send_class"]]+=1
                events.append(e)
                met.append(dict(batch=k,**{a:x for a,x in e.items() if a!="variants"}))
    lower=sum(e["baseline_loss_min"] for e in events)
    upper=sum(e["baseline_loss_max"] for e in events)
    require(lower<=gains<=upper,"telescope")
    return dict(total_trips=trips,common_manifests=unique,old_hits=old,additional=sum(attempts.values()),
        new_status=dict(attempts),verified_vehicles=known,verified_plans=dict(hits),triggers=len(events),
        free_and_wait_exact=sum(e["value_exact"] for e in events),advance_class=dict(classes),
        irrevocable=sum(e["baseline_loss_min"]>0 for e in events),
        tied=sum(e["baseline_loss_max"]==0 for e in events),
        full_ready_optimal=sum(e["send_attains_optimum"] for e in events),
        wait_loss_s=gains,loss_min_s=lower,loss_max_s=upper,
        calendar_s=clock["step"],cases=met)


def execute(out,pinned,log,verify=False,repeat=False):
    cfg,parent,post,original,src,ident,expected=pinned
    if not verify:
        (out/"placements").mkdir()
        (out/"files").mkdir()
    failed=offline.extract_failures(src)
    require(failed==read(parent/"failed.json") and len(failed)==cfg["failed"],"failure record")
    tiling.validate_or_write(out/"failed.json",failed,verify)
    data={}
    active=sorted({k[:-1] for k in src[1] if k not in failed})
    require(2*len(active)==cfg["shown"],"panel")
    names=set()
    start=monotonic()

    def guard():
        if not verify and monotonic()-start>=cfg["stage_seconds"]:
            raise TimeoutError("sparse proof wall-time cap")
    with (corner.Runner() if not verify or repeat else nullcontext()) as worker:
        for ix,f in enumerate(active,1):
            guard()
            relaxed=read(parent/"files"/(f+".json"))
            lib,bases=threshold.evidence(f,src,original,post)
            existing,missing=selection.candidates(lib,relaxed)
            names.update(f+"_"+k+".json" for k in missing)
            require(len(names)<=cfg["missing"],"too many supplemental queries")
            extra,attempts=selection.fresh(cfg,out,f,lib,missing,worker,verify,repeat,guard)
            certificates={**existing,**extra}
            routes=selection.inspect_routes(relaxed,lib,bases,src[2],certificates)
            selection.enhance(lib,extra)
            proofs={}
            decisions={}
            for k,row in routes.items():
                control=src[4][k]["methods"]["R"]
                decisions[k]=opportunities.explain(lib,bases[k],src[2],control,row["exact"]["total_wait_s"],proofs)
            v=dict(reuse=len(existing),attempts=attempts,all_lists=[list(g) for g in selection.loads(relaxed)],
                   certificates=certificates,routes=routes,decisions=decisions,decision_proofs=proofs)
            tiling.validate_or_write(out/"files"/(f+".json"),v,verify)
            data[f]=v
            log(f"{ix}/{len(active)} {f} reusable={len(existing)} additional={len(missing)} proven={len(extra)}")
            del lib,relaxed
            gc.collect()
    result=summarize(data,src[2])
    require(len(names)==cfg["missing"] and set(files(out/"placements"))==names and
            result["total_trips"]==cfg["expected"] and result["common_manifests"]==cfg["unique"]
            and result["old_hits"]+result["additional"]==cfg["unique"]
            and result["triggers"]==cfg["waits"] and result["wait_loss_s"]==
            expected["overall"]["exact"]["saved_ticket_s"],"coverage")
    tiling.validate_or_write(out/"summary.json",result,verify)
    return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verify")
    cli.add_argument("--repeat-search",action="store_true")
    a=cli.parse_args()
    require(not a.repeat_search or a.verify,"--repeat-search requires --verify")
    if a.verify:
        m=recorded(a.verify)
        pinned=inputs()
        require(m["data_hash"]==pinned[5],"data changed")
        result=execute(BASE/a.verify,pinned,lambda s:print(s,flush=True),True,a.repeat_search)
        require(result["verified_vehicles"]==m["verified_vehicles"],"coverage")
        print("Checked fixed vehicle lists, coordinates, counterfactuals and arithmetic. Repeated:",a.repeat_search)
        return
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_sparse")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode="posthoc_sparse",status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD,cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],
           strategy_id="CERTIFY_AREA_PATHS",strategy_version=cfg["version"],random_seed=cfg["seed"],
           environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version()),
           business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1",supply="original K",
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
        m["stage"]="inputs"
        pinned=inputs()
        m.update(data_hash=pinned[5],clock=pinned[4][2],stage="study")
        write(out/"manifest.json",m,"w")
        result=execute(out,pinned,log)
        require(sources()==m["source_hashes"] and inputs()[5]==m["data_hash"],"source drift")
        m.update(status="SUCCESS",verified=True,exit_code=0,stage="complete",
                 verified_vehicles=result["verified_vehicles"])
        log("Technical checks passed. Unconfirmed placements remain open.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
