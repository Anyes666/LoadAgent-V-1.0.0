"""Reproduce service thresholds and capacity relaxations. No new packing calls."""
import argparse
import gc
from time import monotonic
import traceback
import platform
from pathlib import Path
import shutil
import ortools

from experiments.linyi_public_fifo.run import git,now,files,write
from experiments.linyi_public_fifo.inputs import ROOT,read,digest,require
from experiments.linyi_frontier import run as offline
from experiments.linyi_tiling import run as prior
from . import threshold,diagnose,report

BASE=ROOT/"artifacts"/"linyi_service_margin"
HERE=Path(__file__).resolve().parent
CONFIG="bd8ee5b1a283dbad337ac11b4530caf3db43986927ef7ffbc4ecd47dc649fbf6"
CMD="python -B -X utf8 -m experiments.linyi_service_margin.run"


def sources():
    src=prior.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",*(ROOT/"tests").glob("test_linyi_service_margin*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],"protocol")
    post=prior.BASE/cfg["parent"]
    require(digest(post/"manifest.json")==cfg["parent_sha256"],"parent data")
    m=prior.recorded(cfg["parent"])
    prior_cfg,original,src,ident,selected,initial=prior.inputs()
    expected=read(post/"summary.json")
    require(m["data_hash"]==ident and expected["witnessed"]==len(selected)
            and all(x["joint"]==40 for x in expected["overall"].values()) and list(diagnose.LEVELS)==cfg["modes"],
            "unclosed prior study")
    require(src[2]["step"]==cfg["max_delta"] and src[2]["each"]==cfg["quantum"]
            and src[2]["due"]==172800 and len(src[1])==cfg["expected_all"],"input shift")
    require([x["upper"] for x in expected["overall"].values()]==[384,382,381,310],"comparison changed")
    return cfg,post,original,src,ident,expected


def recorded(key):
    require(Path(key).name==key and key.startswith("RUN_") and (BASE/key).resolve().parent==BASE.resolve(),
            "unsafe identifier")
    out=BASE/key
    m=read(out/"manifest.json")
    require(m["run_id"]==key and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["config_hash"]==CONFIG and m["source_hashes"]==files(out/"source")==sources()
            and m["outputs"]==offline.outputs(out),"unverified batch")
    return m


def run(out,pinned,log,verify=False):
    cfg,post,original,src,ident,expected=pinned
    all_data,thresholds={},{}
    if not verify:
        (out/"files").mkdir()
        (out/"thresholds").mkdir()

    def record(path,data):
        prior.validate_or_write(path,data,verify)

    names=sorted({k[:-1] for k in src[1]})
    failed=offline.extract_failures(src)
    require(failed==read(post/"failed.json"),"changed prior failures")
    record(out/"failed.json",failed)
    start=monotonic()
    for ix,f in enumerate(names,1):
        if not verify and monotonic()-start>=cfg["wall_time"]:
            raise TimeoutError("stage time limit")
        if f+"A" in failed:
            confirmed=None
            require(f+"B" in failed,"profile asymmetry")
        else:
            p=(post if f in expected["sources"] else original)/"files"/(f+".json")
            confirmed=read(p)
        d=diagnose.study_file(src,f,confirmed)
        record(out/"files"/(f+".json"),d)
        all_data.update(d)
        chosen=[k for k,r in d.items() if r["full"] and r["modes"]["one"]["physical"]["trips"]<r["baseline_trips"]]
        if chosen:
            lib,bases=threshold.evidence(f,src,original,post)
            for k in chosen:
                require(k in cfg["cases"] and d[k]["modes"]["one"]["physical"]["trips"]==bases[k][3]-1,
                        "threshold coverage")
                v=threshold.analyze(lib,bases[k],src[2])
                record(out/"thresholds"/(k+".json"),v)
                thresholds[k]=v
            del lib
        log(f"{ix}/{len(names)} {f}: paired relaxation values and routes checked")
        gc.collect()
    require(list(thresholds)==cfg["cases"] and set(all_data)==set(src[1]),"scope")
    summary=report.aggregate(all_data,thresholds,src[2])
    require(summary["solved"]==cfg["expected_models"] and summary["complete"]==cfg["expected_full"] and
            summary["decomposition"]["saved_ticket_s"]==expected["overall"]["exact"]["saved_ticket_s"] and
            all(summary["conditions"][m]["physical"]["trips"]==v["upper"]
                for m,v in expected["overall"].items()),"totals")
    record(out/"summary.json",summary)
    return summary


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verify")
    a=cli.parse_args()
    if a.verify:
        m=recorded(a.verify)
        pinned=inputs()
        require(m["data_hash"]==pinned[4],"inputs differ")
        run(BASE/a.verify,pinned,lambda msg:print(msg,flush=True),True)
        print("Verified thresholds and all relaxation paths without new placement searches")
        return
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_margin")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode="posthoc_explanation",status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD,cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],strategy_id="SERVICE_THRESHOLD",
           strategy_version=cfg["version"],random_seed=cfg["seed"],new_physical_queries=0,
           environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version(),
                            ortools=ortools.__version__),
           business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1, lower bounds and service analysis",
           supply="original K",privacy="no registration times or absolute per-ticket waits",data_hash={},
           deployment=False,business_accepted=False)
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
        m["stage"]="input"
        pinned=inputs()
        m["data_hash"]=pinned[4]
        m["clock"]=pinned[3][2]
        m["stage"]="evaluate"
        write(out/"manifest.json",m,"w")
        results=run(out,pinned,log)
        require(sources()==m["source_hashes"] and inputs()[4]==m["data_hash"],"source or input changed")
        m.update(solved=results["solved"],status="SUCCESS",verified=True,exit_code=0,stage="complete")
        log("All diagnostic approaches agreed. Relaxed paths are not physical proofs.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",verified=False,exit_code=1)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
