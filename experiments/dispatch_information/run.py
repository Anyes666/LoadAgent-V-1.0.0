"""Order-preserving counterexamples at existing R waits. Never enter live operations."""
from collections import Counter
from dataclasses import asdict
from time import monotonic
from pathlib import Path
import argparse
import platform
import ortools
import shutil
import traceback

from experiments.linyi_public_fifo.run import write,now,git,files
from experiments.linyi_public_fifo.inputs import read,digest,require,ROOT
from experiments.linyi_frontier import run as offline
from experiments.linyi_tiling import run as tiling
from experiments.linyi_sparse_proofs import run as sparse
from experiments.linyi_six_recheck.journal import read_trace,journal
from experiments.linyi_transfer import policy,review
from . import proof

BASE=ROOT/"artifacts"/"dispatch_information"
HERE=Path(__file__).resolve().parent
CONFIG="d8018227d92f1de7b077c739bc795eb329ceba1656730942d877debadaf887de"
CMD="python -B -X utf8 -m experiments.dispatch_information.run"


def sources():
    src=sparse.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              ROOT/"tests"/"test_dispatch_information.py"]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],"protocol")
    parent=sparse.BASE/cfg["parent"]
    require(digest(parent/"manifest.json")==cfg["parent_sha256"],"parent")
    m=sparse.recorded(cfg["parent"])
    _,_,_,_,src,ident,_=sparse.inputs()
    require(m["data_hash"]==ident and asdict(src[3])==cfg["budget"],"inputs")
    return cfg,parent,None,None,src,ident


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
    cfg,parent,_,_,src,_=pinned
    _,data,c,budget,ledger,_,refs,_=src
    if not verify:
        (out/"traces").mkdir()
    loss={(x["batch"],x["slot"]):x["baseline_loss_min"] for x in read(parent/"summary.json")["cases"]}
    require(len(loss)==cfg["expected"],"coverage")
    start=monotonic()
    rows=[]
    eligible=[]
    missing={}
    modes=Counter()
    for key,(case,scans,days) in sorted(data.items()):
        if not ledger[key]["methods"]["R"]["full"]:
            continue
        eligible.append(key)
        hist,_=read_trace(refs["R"],key,"R",scans,c["step"])
        require(len(scans)==60 and sum(v[0] for v in case.ledger.values())==400,"shipments")
        for i,x in enumerate(hist):
            if not verify and monotonic()-start>cfg["seconds"]:
                raise TimeoutError("supplement budget")
            modes[x["action"]]+=1
            if x["sent"]:
                require(x["action"]=="SEND","action")
                continue
            if not x["ready"]:
                require(x["action"]=="EMPTY","empty action")
                continue
            require((key,i) in loss and len(rows)<len(loss) and x["action"]=="WAIT","other divergence")
            tag=key+"-"+str(i)
            r=dict(batch=key,slot=i,ready=x["ready"],pending=x["pending"],
                   permit=len(x["forecast"]),hindsight_loss_s=loss[key,i])
            nxt=proof.schedule(scans,days,c,i,x)
            if not nxt:
                r["status"]="NO_CALENDAR"
            else:
                alt,end=nxt
                if not verify:
                    with journal(out/"traces"/(tag+"_R.jsonl.gz")) as emit:
                        policy.simulate(case,alt,days,c,"R",emit,budget,cfg["cap"])
                events,queries=read_trace(out,tag,"R",alt,c["step"])
                metrics=review.validate(case,alt,days,c,"R",events,queries,budget,cfg["cap"])
                r.update(proof.compare(case,alt,c,events,hist,i,end,metrics))
            rows.append(r)
            if r["status"]!="CERTIFIED":
                missing.setdefault(key,[]).append(i)
            log(f"{len(rows)}/{len(loss)} {tag} {r['status']}")
    require(len(eligible)==cfg["complete"] and {(r['batch'],r['slot']) for r in rows}==set(loss),"input coverage")
    z=dict(attempts=len(rows),complete=len(eligible),modes=dict(modes),statuses=dict(Counter(r["status"] for r in rows)),
           certified_batches=len(eligible)-len(missing),gaps=missing,
           by_time_alone=sum(not r.get("unsent",1) and r["interval_only"]>r["after_wait"] for r in rows),
           strict_wait_improvements_blocked_s=sum(r["hindsight_loss_s"] for r in rows if r["batch"] not in missing),
           synthetic=True,rows=rows)
    tiling.validate_or_write(out/"summary.json",z,verify)
    return z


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
        print("Rechecked decision prefixes, forced departures, time windows and complete vehicle manifests.")
        return
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_information")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode="constructed_same_history",status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD,cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],
           strategy_id="SAME_PREFIX_REFERENCE_R",strategy_version=cfg["version"],random_seed=cfg["seed"],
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
        m["stage"]="inputs"
        pinned=inputs()
        m.update(data_hash=pinned[5],clock=pinned[4][2],stage="study")
        write(out/"manifest.json",m,"w")
        result=execute(out,pinned,log)
        require(sources()==m["source_hashes"] and inputs()[5]==m["data_hash"],"source drift")
        m.update(status="SUCCESS",verified=True,exit_code=0,stage="complete",
                 attempts=result["attempts"])
        log("Adversarial continuation check complete. Proof witnesses are artificial, not original operating outcomes.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()

