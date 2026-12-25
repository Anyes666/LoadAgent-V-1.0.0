"""Two isolated online stages. Use --verify for a non-solving replay."""
import argparse
import platform
from pathlib import Path
import shutil
import traceback

import ortools

from experiments.linyi_public_fifo.run import git,now,files,write
from experiments.linyi_public_fifo.inputs import ROOT,read,digest,require
from experiments.linyi_frontier import run as offline
from experiments.linyi_frontier.evidence import pin
from experiments.linyi_transfer import run as previous
from . import panel,score

BASE=ROOT/"artifacts"/"linyi_signal"
HERE=Path(__file__).resolve().parent
CONFIG="f50d5fb343e7c086c3030712d18834537166b1da98569983d87d08b750f3fc40"
COMMAND="python -B -X utf8 -m experiments.linyi_signal.run"
ARCHIVED="RUN_20261217_192526_online"
ARCHIVED_SHA="f716dec3c5349b41e95ffab594de7a93e04c91759f42b29343bb41fff58de9a4"


def sources():
    src=offline.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_signal*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol"],"signal protocol")
    src=pin()
    require(src[0]["development"]==cfg["parent_dev"] and src[0]["development_sha256"]==cfg["parent_sha256"]
            and cfg["cap"]==128 and cfg["arms"]==list(panel.ARMS)==list(score.METHODS) and
            cfg["pairs"]==list(score.PRIMARY) and cfg["workers"]==1 and
            cfg["delay_cap_s"]==src[2]["step"]==14400 and
            all(cfg[k]==v for k,v in src[0]["budget"].items()),"base rule or budget")
    return (cfg,*src[1:]),offline.check_identifiers(src)


def incomplete(name):
    """Only recover the exact frozen run whose sole failure was table export."""
    require(name==ARCHIVED,"wrong failed batch")
    folder=BASE/name
    m=read(folder/"manifest.json")
    require(digest(folder/"manifest.json")==ARCHIVED_SHA and m["run_id"]==name and m["status"]=="FAILED"
            and m["stage"]=="run" and m["mode"]=="online" and m["exit_code"]==1
            and m["config_hash"]==CONFIG and m["source_hashes"]==files(folder/"source")
            and m["outputs"]==offline.outputs(folder),"failed batch changed")
    changes={"experiments/linyi_signal/run.py","experiments/linyi_signal/panel.py","tests/test_linyi_signal_panel.py"}
    revised=sources()
    require(set(m["source_hashes"])==set(revised) and
            all(h==revised[k] for k,h in m["source_hashes"].items() if k not in changes),
            "policy, checker, scoring or configuration changed")
    prior=BASE/m["previous"]
    pilot=read(prior/"manifest.json")
    require(digest(prior/"manifest.json")==m["previous_hash"] and pilot["mode"]=="pilot"
            and pilot["verified"] and pilot["status"]=="SUCCESS" and pilot["outputs"]==offline.outputs(prior)
            and m["source_hashes"]==pilot["source_hashes"]==files(prior/"source"),"pilot evidence")
    require("计分输出须为已有空目录" in (folder/"failure.log").read_text(encoding="utf8")
            and "80/80 " in (folder/"run.log").read_text(encoding="utf8")
            and len(files(folder/"traces"))==320,"not a complete scoring-only recovery")
    return m


def recovery_equal(out,name,ident):
    src=BASE/name
    require(incomplete(name)["data_hash"]==ident,"changed inputs during recovery")
    require(files(src/"traces")==files(out/"traces") and
            all(digest(out/"analysis"/k)==v for k,v in files(src/"analysis").items()),
            "different trajectory or side table in recovery")


def recorded(name,stage):
    require(Path(name).name==name and name.startswith("RUN_") and (BASE/name).resolve().parent==BASE.resolve(),
            "invalid signal directory")
    target=BASE/name
    m=read(target/"manifest.json")
    require(m["run_id"]==name and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["mode"]==stage and m["config_hash"]==CONFIG and m["source_hashes"]==files(target/"source")==sources()
            and m["outputs"]==offline.outputs(target),"signal batch changed")
    if stage=="pilot":
        require(m["synthetic_traces"]==175 and m["regression_traces"]==2 and m["previous"] is None,
                "missing check")
    else:
        prior=m["previous"]
        recorded(prior,"pilot")
        require(digest(BASE/prior/"manifest.json")==m["previous_hash"] and m["fresh_trajectories"]==(
                0 if m.get("recovered_from") else 320)
                and m["certified_prior"]==80,"prerequisite changed")
        if m.get("recovered_from"):
            require(m["recovered_trajectories"]==320 and m["recovered_sha256"]==ARCHIVED_SHA,"recovery size")
            recovery_equal(target,m["recovered_from"],m["data_hash"])
    return m


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode",choices=("pilot","online"))
    cli.add_argument("--verify")
    cli.add_argument("--after")
    cli.add_argument("--recover",help="Recompute scores from a complete set of archived decisions")
    a=cli.parse_args()
    runner=panel.demonstration if a.mode=="pilot" else panel.panel
    if a.verify:
        require(not a.after and not a.recover,"verification needs only the batch name")
        record=recorded(a.verify,a.mode)
        src,ident=inputs()
        require(ident==record["data_hash"],"source changed")
        runner(BASE/a.verify,src,True,lambda s:print(s,flush=True))
        print("All decisions and accounting verified without new packing searches")
        return
    require((a.mode=="online")==bool(a.after),"specify --after with the pilot only for online")
    if a.recover:
        require(a.mode=="online","online score recovery only")
        incomplete(a.recover)
    if a.after:
        recorded(a.after,"pilot")
    cfg=read(HERE/"design.json")
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_")+a.mode
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    m=dict(run_id=key,started_at=start.isoformat(),mode=a.mode,
        previous=a.after,previous_hash=digest(BASE/a.after/"manifest.json") if a.after else None,
        command=COMMAND+" "+a.mode+(" --after "+a.after if a.after else "")+(
                       " --recover "+a.recover if a.recover else ""),
        cwd=str(ROOT),status="PARTIAL",stage="snapshot",exit_code=None,verified=False,
        algorithm_version=cfg["version"],strategy_id=cfg["arms"],strategy_version=cfg["version"],
        git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
        git_dirty=bool(git("status","--porcelain")),source_hashes=sources(),config_hash=CONFIG,
        data_hash={},business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1",
        environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version(),
                         ortools=ortools.__version__),random_seed=cfg["seed"],supply="original K, no replenishment",
        solver=dict(package="ortools",version=ortools.__version__,workers=cfg["workers"],max_nodes=cfg["max_nodes"],
                    deterministic_limit=cfg["deterministic_limit"],seed=cfg["seed"]),
        parameters=dict(design=cfg),privacy="private clock inputs only in memory, no individual absolute waits",
        business_accepted=False,deployment=False)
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
        require(files(out/"source")==m["source_hashes"],"source snapshot")
        m["stage"]="inputs"
        src,ident=inputs()
        m["data_hash"]=ident
        m["parameters"]["clock"]=src[2]
        m["stage"]="run"
        write(out/"manifest.json",m,"w")
        if a.recover:
            m.update(recovered_from=a.recover,recovered_sha256=ARCHIVED_SHA,recovered_trajectories=320)
            require(incomplete(a.recover)["data_hash"]==ident,"different original panel")
            shutil.copytree(BASE/a.recover/"traces",out/"traces")
            log("Recovery from "+a.recover+" without new decisions or solver calls")
            results=runner(out,src,False,log,replay=True)
            recovery_equal(out,a.recover,ident)
        else:
            results=runner(out,src,False,log)
        require(sources()==m["source_hashes"] and inputs()[1]==ident,"source or input shift")
        if a.mode=="pilot":
            m.update(synthetic_traces=175,regression_traces=2)
        else:
            require(len(results["evaluated_combinations"])==80,"evaluation coverage")
            m.update(fresh_trajectories=0 if a.recover else 320,certified_prior=80)
        log("Technical checks passed. Service and outcome comparisons remain separate.")
        m.update(status="SUCCESS",stage="completed",exit_code=0,verified=True)
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
