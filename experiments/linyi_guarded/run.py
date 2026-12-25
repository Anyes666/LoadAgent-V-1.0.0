"""Bounded follow-up on historical 10-kind traces. Retain all negative outcomes."""
import argparse
from pathlib import Path
import platform
import shutil
import traceback
import ortools

from experiments.linyi_public_fifo.run import now,files,git,write
from experiments.linyi_public_fifo.inputs import ROOT,digest,read,require
from experiments.linyi_signal import run as signal
from experiments.linyi_frontier.run import outputs
from . import policy,score,experiment

BASE=ROOT/"artifacts"/"linyi_guarded"
HERE=Path(__file__).resolve().parent
CONFIG="656559e6c7d00a6abbb5cc7b75fe37f28ba247c9b6d9f0b25e94e1fef1f09624"
CMD="python -B -X utf8 -m experiments.linyi_guarded.run"


def sources():
    src=signal.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_guarded*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_hash"] and
            cfg["added"]==list(policy.ARMS) and cfg["methods"]==list(score.METHODS) and
            cfg["primary"]==list(score.PRIMARY),"protocol")
    old=signal.BASE/cfg["previous_signal"]
    require(digest(old/"manifest.json")==cfg["previous_hash"],"unknown signal run")
    m=signal.recorded(cfg["previous_signal"],"online")
    src,ident=signal.inputs()
    require(ident==m["data_hash"] and all(cfg[k]==src[0][k] for k in
            ("seed","max_nodes","deterministic_limit","workers","cap","n_series")),"different panel")
    return cfg,src,old,ident


def recorded(name,mode):
    require(Path(name).name==name and name.startswith("RUN_") and (BASE/name).resolve().parent==BASE.resolve(),
            "invalid guard directory")
    target=BASE/name
    m=read(target/"manifest.json")
    require(m["run_id"]==name and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["mode"]==mode and m["config_hash"]==CONFIG and m["source_hashes"]==files(target/"source")==sources()
            and m["outputs"]==outputs(target),"batch changed")
    if mode=="pilot":
        require(m["synthetic"]==175 and not m["previous"],"toy coverage")
    else:
        p=m["previous"]
        recorded(p,"pilot")
        require(digest(BASE/p/"manifest.json")==m["previous_hash"] and m["screened"]==400 and
                0<=m["fresh"]<=100 and m["inherited"]==240,"count or reference")
    return m


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode",choices=("pilot","study"))
    cli.add_argument("--after")
    cli.add_argument("--verify")
    a=cli.parse_args()
    runner=experiment.pilot if a.mode=="pilot" else experiment.execute
    if a.verify:
        require(not a.after,"no pilot switch for verification")
        m=recorded(a.verify,a.mode)
        pinned=inputs()
        require(m["data_hash"]==pinned[3],"changed data")
        count=runner(BASE/a.verify,pinned,True,lambda s:print(s,flush=True))
        require(count==m["fresh"],"incremental count changed")
        print("All branch points, causal decisions, certificates and ledgers verified from saved records")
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
                            ortools=ortools.__version__),
           business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1, guarded timing",supply="original K",
           privacy="no registration times or absolute per-ticket delays",data_hash={},deployment=False,
           business_accepted=False,timing="Partly reused R evidence. No run-time claim.")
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
            m.update(synthetic=175,synthetic_baselines=35)
        else:
            m.update(screened=400,inherited=240)
        m.update(status="SUCCESS",verified=True,exit_code=0,stage="complete",fresh=count)
        log("Technical checks passed. Service gates are reported separately.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",verified=False,exit_code=1)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
