"""Bounded plans using only pre-announced data and independently placed loads."""
import argparse
import ortools
from pathlib import Path
from time import monotonic
import platform
import shutil
import traceback

from experiments.linyi_public_fifo.run import write,now,git,files
from experiments.linyi_public_fifo.inputs import read,digest,require,ROOT
from experiments.linyi_frontier import run as offline
from experiments.linyi_tiling import run as tiling
from experiments.linyi_tiling import corner
from experiments.linyi_signal import panel as previous
from experiments.linyi_notice import run as notice,replay
from . import panel
import subprocess

BASE=ROOT/"artifacts"/"linyi_window_plan"
HERE=Path(__file__).resolve().parent
CONFIG="cf27ddf2977d49d26e4d2955f01e6d5793cd5c03b0380c81a74612b72950b64a"
CMD="python -B -X utf8 -m experiments.linyi_window_plan.run"


def sources():
    src=notice.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_window_plan*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],
            "protocol")
    parent=notice.BASE/cfg["parent"]
    require(digest(parent/"manifest.json")==cfg["parent_sha256"],"parent")
    m=notice.recorded(cfg["parent"])
    prev,_,proof,_,src,ident=notice.inputs()
    require(m["data_hash"]==ident and cfg["horizons"]==prev["horizons"],"source changed")
    return cfg,parent,proof,prev,src,ident


def recorded(name):
    require(Path(name).name==name and name.startswith("RUN_") and (BASE/name).resolve().parent==BASE.resolve(),
            "batch identifier")
    out=BASE/name
    m=read(out/"manifest.json")
    require(m["run_id"]==name and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["config_hash"]==CONFIG and m["source_hashes"]==files(out/"source")==sources()
            and m["outputs"]==offline.outputs(out),"changed batch")
    return m


def execute(out,pinned,log,verify=False):
    cfg,parent,proof,prev,src,ident=pinned
    _,items,c,budget,ledger,_,refs,_=src
    if not verify:
        (out/"files").mkdir()
    failed=offline.extract_failures(src)
    require(failed==read(parent/"failed.json") and len(failed)==cfg["failed"],"failure record")
    tiling.validate_or_write(out/"failed.json",failed,verify)
    groups={}
    start=monotonic()
    checks=0
    def guard(request=False):
        nonlocal checks
        if not verify and monotonic()-start>=cfg["stage_seconds"]:
            raise TimeoutError("window cutoff")
        if request:
            require(checks<cfg["max_checks"],"window trial limit")
            checks+=1
    with corner.Runner() as worker:
        for ix,(key,data) in enumerate(sorted(items.items()),1):
            guard()
            ref,metrics=previous.trace(refs["R"],key,"R",data,c,budget,prev["cap"],legacy=True)
            require(previous.reference_matches(ledger[key]["methods"]["R"]["timeline"],ref),"reference identity")
            control=replay.reference(ref)
            result=panel.evaluate(data,c,control,worker,cfg,guard)
            groups[key]=result
            tiling.validate_or_write(out/"files"/(key+".json"),result,verify)
            if ix%5==0 or result["offers"]:
                log(f"{ix}/{len(items)} {key} offers={len(result['offers'])} total checks={checks}")
    # The all-information answers and F plans are used for evaluation only after saving proposals.
    ideals={k:v for f in sorted((proof/"files").glob("*.json")) for k,v in read(f)["cases"].items()}
    require(set(groups)==set(ideals)|set(failed) and not set(ideals).intersection(failed),"incomplete panel")
    result=panel.summarize(groups,cfg["horizons"],read(parent/"summary.json"),ideals)
    require(checks==result["attempts"] and result["offers"]==cfg["waits"]*len(cfg["horizons"]),"coverage")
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
        require(result["attempts"]==m["attempts"],"coverage")
        print("Recomputed all windows and fresh layouts from their causal views.")
        return
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_window")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode="masked_closed_plan",status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD,cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],
           strategy_id="CLOSED_AREA_THEN_CERTIFY",strategy_version=cfg["version"],random_seed=cfg["seed"],
           environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version(),ortools=ortools.__version__),
           business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1",supply="original K",
           privacy="no ticket scans or absolute per-ticket wait times",data_hash={},deployment=False,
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
        for name in ("java","javac"):
            m["environment"][name]=subprocess.check_output([name,"-version"],stderr=subprocess.STDOUT,
                                                           encoding="utf8").splitlines()[0]
        m["stage"]="inputs"
        pinned=inputs()
        m.update(data_hash=pinned[5],clock=pinned[4][2],stage="study")
        write(out/"manifest.json",m,"w")
        result=execute(out,pinned,log)
        require(sources()==m["source_hashes"] and inputs()[5]==m["data_hash"],"source drift")
        m.update(status="SUCCESS",verified=True,exit_code=0,stage="complete",
                 attempts=result["attempts"])
        log("Audited every block and shipment. Given accurate pre-advice only.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
