"""Bounded dispatch segments with strict ticket protection. Retrospective only."""
import argparse
from collections import Counter
from pathlib import Path
from time import monotonic
import gc
import platform
import shutil
import traceback

from experiments.linyi_public_fifo.run import write,now,git,files
from experiments.linyi_public_fifo.inputs import read,digest,require,ROOT
from experiments.linyi_frontier import run as offline
from experiments.linyi_tiling import run as tiling
from experiments.linyi_service_margin import threshold
from experiments.linyi_sparse_proofs import run as sparse,selection
from . import segments,twins

BASE=ROOT/"artifacts"/"linyi_rejoin"
HERE=Path(__file__).resolve().parent
CONFIG="76a6051e604f6b7d8c76b43a77c953600c0436f24121383efdcb949c0d84b8ac"
CMD="python -B -X utf8 -m experiments.linyi_rejoin.run"


def sources():
    src=sparse.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_rejoin*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],
            "protocol")
    parent=sparse.BASE/cfg["parent"]
    require(digest(parent/"manifest.json")==cfg["parent_sha256"],"parent")
    m=sparse.recorded(cfg["parent"])
    _,_,post,original,src,ident,expected=sparse.inputs()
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


def sum_curve(data,spans,which):
    result=[]
    for i,h in enumerate(spans):
        row=dict(span=h)
        for status in ("possible","verified"):
            plans={k:v["panels"][status][which]["results"][i] for k,v in data.items()}
            for name in ("best","local"):
                rows={k:p[name] for k,p in plans.items()}
                row[status+"_"+name]=dict(saved_s=sum(r["saved_s"] for r in rows.values()),
                    earlier=sum(r["earlier"] for r in rows.values()),
                    improved=sum(r["saved_s"]>0 for r in rows.values()),
                    blocks=sum(len(r["selected"]) for r in rows.values()),
                    by_clock={d:sum(r["saved_s"] for k,r in rows.items() if k.endswith(d)) for d in "AB"})
        row["equal_batches"]=sum(v["panels"]["possible"][which]["results"][i]["best"]["saved_s"]==
                                 v["panels"]["verified"][which]["results"][i]["best"]["saved_s"]
                                 for v in data.values())
        result.append(row)
    return result


def summarize(data,spans):
    calls=[dict(batch=k,**e) for k,v in data.items() for e in v["decisions"]]
    return dict(batches=len(data),waits=len(calls),rows=calls,
        exact_return_bounds={w:sum(e["possible"][w]==e["verified"][w] for e in calls) for w in ("full","any")},
        earliest={w:dict(Counter(str(e["verified"][w]) for e in calls)) for w in ("full","any")},
        curves={w:sum_curve(data,spans,w) for w in ("full","any")})


def execute(out,pinned,log,verify=False):
    cfg,parent,post,original,src,ident,expected=pinned
    if not verify:
        (out/"files").mkdir()
    failed=offline.extract_failures(src)
    require(failed==read(parent/"failed.json") and len(failed)==cfg["failed"],"failure record")
    tiling.validate_or_write(out/"failed.json",failed,verify)
    tiling.validate_or_write(out/"twins.json",twins.prove(),verify)
    data={}
    active=sorted({k[:-1] for k in src[1] if k not in failed})
    require(2*len(active)==cfg["shown"],"panel")
    start=monotonic()
    for ix,f in enumerate(active,1):
        if not verify and monotonic()-start>=cfg["stage_seconds"]:
            raise TimeoutError("rejoin wall-time cap")
        fixed=read(parent/"files"/(f+".json"))
        lib,bases=threshold.evidence(f,src,original,post)
        selection.enhance(lib,fixed["certificates"])
        certificates={}
        output={}
        for k,old in fixed["decisions"].items():
            control=src[4][k]["methods"]["R"]
            data[k]=output[k]=segments.combine(lib,bases[k],src[2],control,old,cfg["horizons"],certificates)
        obj=dict(cases=output,certificates=certificates)
        tiling.validate_or_write(out/"files"/(f+".json"),obj,verify)
        log(f"{ix}/{len(active)} {f} cases={len(output)} proofs={len(certificates)}")
        del lib,fixed
        gc.collect()
    result=summarize(data,cfg["horizons"])
    require(result["waits"]==cfg["waits"] and result["batches"]==cfg["shown"] and
            result["curves"]["any"][-1]["verified_best"]["saved_s"]==
            expected["overall"]["exact"]["saved_ticket_s"],"coverage")
    tiling.validate_or_write(out/"summary.json",result,verify)
    return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verify")
    a=cli.parse_args()
    if a.verify:
        m=recorded(a.verify)
        pinned=inputs()
        require(m["data_hash"]==pinned[5],"data changed")
        result=execute(BASE/a.verify,pinned,lambda s:print(s,flush=True),True)
        require(result["exact_return_bounds"]==m["exact_return_bounds"],"coverage")
        print("Checked every return, assembled routes, conditional optima and curves.")
        return
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_rejoin")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode="retrospective_dispatch_blocks",status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD,cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],
           strategy_id="EXACT_SEGMENTS",strategy_version=cfg["version"],random_seed=cfg["seed"],
           environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version()),
           business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1",supply="original K",
           privacy="only the artificial twins include ticket registration times",data_hash={},deployment=False,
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
        m["stage"]="inputs"
        pinned=inputs()
        m.update(data_hash=pinned[5],clock=pinned[4][2],stage="study")
        write(out/"manifest.json",m,"w")
        result=execute(out,pinned,log)
        require(sources()==m["source_hashes"] and inputs()[5]==m["data_hash"],"source drift")
        m.update(status="SUCCESS",verified=True,exit_code=0,stage="complete",
                 exact_return_bounds=result["exact_return_bounds"])
        log("Passed control and dispatch checks. Not an online signal.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
