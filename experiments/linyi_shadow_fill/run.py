"""Compare continuations following one predeclared, causally triggered advance."""
import argparse
from pathlib import Path
import platform
import shutil
import traceback
import ortools

from experiments.linyi_public_fifo.run import now,files,git,write
from experiments.linyi_public_fifo.inputs import ROOT,digest,read,require
from experiments.linyi_guarded import run as guarded
from experiments.linyi_frontier.run import outputs
from . import study,score

BASE=ROOT/"artifacts"/"linyi_shadow_fill"
HERE=Path(__file__).resolve().parent
CONFIG="9b1ceeb8f82a3abc35b24c1b742310ec4e6dc542bf80cc236e414d229e9439cc"
CMD="python -B -X utf8 -m experiments.linyi_shadow_fill.run"


def sources():
    src=guarded.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_shadow_fill*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol"] and
            cfg["methods"]==list(score.METHODS) and cfg["pairs"]==list(score.PRIMARY),"design")
    old=guarded.BASE/cfg["parent"]
    require(digest(old/"manifest.json")==cfg["parent_sha256"],"wrong guard panel")
    m=guarded.recorded(cfg["parent"],"study")
    prior,src,_,ident=guarded.inputs()
    require(cfg["guards"]==prior["added"] and ident==m["data_hash"] and m["fresh"]==cfg["first_changes"]
            and all(cfg[k]==prior[k] for k in ("seed","max_nodes","deterministic_limit","workers","cap")),
            "wrong chain of evidence")
    first=read(old/"analysis"/"first.json")
    require(len({(key,x[a]) for key,x in first.items() for a in cfg["guards"] if x[a] is not None})
            ==cfg["max_distinct"],"starts")
    return cfg,src,old,ident


def recorded(name,mode):
    require(Path(name).name==name and name.startswith("RUN_") and (BASE/name).resolve().parent==BASE.resolve(),
            "wrong shadow directory")
    target=BASE/name
    m=read(target/"manifest.json")
    require(m["run_id"]==name and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["mode"]==mode and m["config_hash"]==CONFIG and m["source_hashes"]==files(target/"source")==sources()
            and m["outputs"]==outputs(target),"changed batch")
    if mode=="pilot":
        require(m["synthetic"]==175 and not m["previous"],"pilot coverage")
    else:
        p=m["previous"]
        recorded(p,"pilot")
        require(digest(BASE/p/"manifest.json")==m["previous_hash"] and m["covered_gates"]==400 and
                m["activated"]==38 and m["suffixes"]==76,"prefixes or prerequisite")
    return m


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode",choices=("pilot","study"))
    cli.add_argument("--after")
    cli.add_argument("--verify")
    a=cli.parse_args()
    runner=study.pilot if a.mode=="pilot" else study.study
    if a.verify:
        require(not a.after,"no pilot switch for verification")
        m=recorded(a.verify,a.mode)
        pinned=inputs()
        require(m["data_hash"]==pinned[3],"changed data")
        count=runner(BASE/a.verify,pinned,True,lambda s:print(s,flush=True))
        require(count==m["activated"],"activation count changed")
        print("Verified all activations, three continuations, paired scores and copied diagnostics")
        return
    require((a.mode=="study")==bool(a.after),"specify --after for study only")
    if a.after:
        recorded(a.after,"pilot")
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_")+a.mode
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode=a.mode,status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD+" "+a.mode+(" --after "+a.after if a.after else ""),
           cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,previous=a.after,
           previous_hash=digest(BASE/a.after/"manifest.json") if a.after else None,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],
           strategy_id=cfg["methods"],strategy_version=cfg["version"],random_seed=cfg["seed"],
           environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version(),
                            ortools=ortools.__version__),business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1, first intervention",
           supply="original K",privacy="no registration times or absolute per-ticket delays",data_hash={},
           deployment=False,business_accepted=False,timing="Audited control logs reused for paired timing. No speed claim.")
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
        require(files(out/"source")==m["source_hashes"],"source copy changed")
        m["stage"]="inputs"
        pinned=inputs()
        m["data_hash"]=pinned[3]
        m["clock"]=pinned[1][2]
        m["stage"]="evaluate"
        write(out/"manifest.json",m,"w")
        count=runner(out,pinned,False,log)
        require(sources()==m["source_hashes"] and inputs()[3]==m["data_hash"],"source or input changed")
        if a.mode=="pilot":
            m.update(synthetic=175)
        else:
            m.update(covered_gates=400)
        m.update(status="SUCCESS",verified=True,exit_code=0,stage="complete",activated=count,suffixes=2*count)
        log("Technical checks passed. Evaluate service and efficiency separately.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
