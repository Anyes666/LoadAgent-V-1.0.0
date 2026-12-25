"""Pinned offline diagnostic. Historical traces and checkpoints remain immutable."""
import argparse
import gc
import json
import platform
from pathlib import Path
from time import monotonic
import shutil
import traceback

import ortools

from experiments.linyi_public_fifo.run import git,now,files,write
from experiments.linyi_public_fifo.inputs import ROOT,read,digest,require
from experiments.linyi_transfer import run as old
from .evidence import HERE,CONFIG,pin,acquire,extract_failures
from .frontier import MODES
from .refine import run_file
from .hands import evaluate

BASE=ROOT/"artifacts"/"linyi_frontier"
COMMAND="python -B -X utf8 -m experiments.linyi_frontier.run"
LIST=("__init__.py","protocol.md","design.json","frontier.py","library.py","refine.py","evidence.py",
      "geometry.py","run.py","hands.py","crosscheck.py")


def sources():
    base=old.sources()
    for p in [*(HERE/q for q in LIST), *(ROOT/"tests").glob("test_linyi_frontier*.py")]:
        base[p.relative_to(ROOT).as_posix()]=digest(p)
    return base


def outputs(target):
    return {k:v for k,v in files(target).items() if k!="manifest.json" and not k.startswith("source/")}


def recorded(name):
    require(Path(name).name==name and name.startswith("RUN_") and (BASE/name).resolve().parent==BASE.resolve(),
            "unsafe input name")
    folder=BASE/name
    m=read(folder/"manifest.json")
    require(m["run_id"]==name and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["config_hash"]==CONFIG and m["source_hashes"]==files(folder/"source")==sources()
            and m["outputs"]==outputs(folder),"invalid archived evidence")
    return m


def estimates(q):
    """All totals use common full batches only. Preserve coverage in prior ledger."""
    acc={}
    for mode in MODES:
        pairs=[p["scenarios"][mode] for p in q.values()]
        caps=[r["upper"] for r in pairs]
        acc[mode]=dict(batches=len(pairs),baseline=sum(z["reference"]["trips"] for z in q.values()),
            lower=sum(r["lower"]["trips"] for r in pairs),upper=sum(r["trips"] for r in caps),
            closed=sum(i["trips_proved"] for i in pairs),joint=sum(i["both_proved"] for i in pairs),
            saved_ticket_s=sum(i["saved_ticket_s"] for i in caps),saved_trips=sum(i["saved_trips"] for i in caps),
            trips_strict=sum(i["saved_trips"]>0 for i in caps),
            more_wait_batches=sum(i["saved_ticket_s"]<0 for i in caps),
            larger_peaks=sum(i["delay_peak_change_s"]>0 for i in caps),
            late_departures=sum(i["late_departures"] for i in caps),
            at_least_step=sum(i["delayed_at_least_4h"] for i in caps),
            later_slot=sum(i["later_slot"] for i in caps),
            max_postponement=max(i["max_extra_wait_s"] for i in caps))
    return acc


def check_identifiers(src):
    cfg,panel,c,budget,ledger,bounds,refs,book=src
    return dict(development=cfg["development_sha256"],prior=cfg["proof_hashes"],clock_sources=book,
                parent=read(old.BASE/cfg["development"]/"manifest.json")["data_hash"]["archive"])


def run_instance(out,src,log,verify=False):
    cfg,panel,c,budget,ledger,bounds,refs,book=src
    for wave,key in ((0,"no_more"),(1,"later_order")):
        path=out/(key+".json")
        if verify:
            artifact=read(path)
            require(evaluate(wave,artifact)==artifact,"artificial example")
        else:
            write(path,evaluate(wave))
    log("Artificial examples matched")
    failed=extract_failures(src)
    if not verify:
        write(out/"failed.json",failed)
        (out/"files").mkdir()
    else:
        require(read(out/"failed.json")==failed,"failure ledger")
    selection=sorted({key[:-1] for key in panel if key not in failed})
    require(len(selection)==cfg["known_counts"]["full_files"] and
            len(failed)+2*len(selection)==len(panel),"development coverage")
    final={}
    current={}
    start=monotonic()
    for f in selection:
        lib,bases=acquire(f,src)
        expected=out/"files"/(f+".json")
        queries=out/"files"/(f+".jsonl")
        cap=cfg["new_checks_limit_per_file"]
        if verify:
            prior=read(expected)
            history=[json.loads(s) for s in queries.read_text(encoding="utf8").splitlines()]
            result=run_file(lib,bases,c,budget,cap,None,None,history,prior["stop"])
            require(result==prior,"different file replay "+f)
        else:
            def time_left():
                return monotonic()-start<cfg["check_cutoff_seconds"]
            with queries.open("x",encoding="utf8",newline="\n") as fd:
                def save(x):
                    fd.write(json.dumps(x,separators=(",",":"))+"\n")
                    fd.flush()
                result=run_file(lib,bases,c,budget,cap,time_left,save)
            write(expected,result)
        current[f]={a:result[a] for a in ("queries","placed","infeasible","unresolved","stop","nodes","edges")}
        final.update(result["results"])
        lo,hi=result["results"][f+"A"]["scenarios"]["due"],result["results"][f+"B"]["scenarios"]["due"]
        log(f'{len(current)}/{len(selection)} {f} {result["stop"]} fresh={result["queries"]}, '
            f'A=[{lo["lower"]["trips"]},{lo["upper"]["trips"]}] B=[{hi["lower"]["trips"]},{hi["upper"]["trips"]}]')
        del lib,result
        gc.collect()
    summary=dict(known=cfg["known_counts"],prior_infeasible=len(failed),sources=current,
                 total_new_checks=sum(v["queries"] for v in current.values()),
                 real_unknown=sum(v["unresolved"] for v in current.values()),overall=estimates(final),
                 by_profile={k:estimates({key:v for key,v in final.items() if key.endswith(k)}) for k in ("A","B")})
    require(set(failed)|set(final)==set(panel) and set(failed).isdisjoint(final),"ledger mismatch")
    if verify:
        require(read(out/"summary.json")==summary,"totals differ")
    else:
        write(out/"summary.json",summary)
    return summary


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verify")
    args=cli.parse_args()
    if args.verify:
        record=recorded(args.verify)
        src=pin()
        require(check_identifiers(src)==record["data_hash"],"input drift")
        run_instance(BASE/args.verify,src,print,True)
        print("Verified all archived bounds and loading plans")
        return
    start=now()
    cfg=read(HERE/"design.json")
    key=start.strftime("RUN_%Y%m%d_%H%M%S_offline")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    manifest=dict(run_id=key,started_at=start.isoformat(),mode="development_full_information",
        command=COMMAND,cwd=str(ROOT),status="PARTIAL",stage="snapshot",exit_code=None,verified=False,
        algorithm_version=cfg["version"],strategy_id=list(MODES),strategy_version=cfg["version"],
        git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
        git_dirty=bool(git("status","--porcelain")),source_hashes=sources(),config_hash=CONFIG,
        data_hash={},business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1, offline relaxation",
        environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version(),
                         ortools=ortools.__version__),random_seed=cfg["seed"],supply="original K, no replenishment",
        solver=dict(package="ortools",version=ortools.__version__,workers=cfg["workers"],**cfg["budget"]),
        parameters=dict(design=cfg),privacy="no individual registration timestamps or absolute ticket waits",
        business_accepted=False,deployment=False)
    write(out/"manifest.json",manifest)
    def log(line):
        with (out/"run.log").open("a",encoding="utf8") as handle:
            print(now().isoformat(),line,file=handle)
        print(line,flush=True)
    try:
        for p in manifest["source_hashes"]:
            target=out/"source"/p
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/p,target)
        require(files(out/"source")==manifest["source_hashes"],"snapshot")
        manifest["stage"]="inputs"
        src=pin()
        manifest["data_hash"]=check_identifiers(src)
        manifest["parameters"]["clock"]=src[2]
        manifest["stage"]="comparison"
        write(out/"manifest.json",manifest,"w")
        totals=run_instance(out,src,log)
        require(sources()==manifest["source_hashes"] and check_identifiers(pin())==manifest["data_hash"],
                "source or input drift")
        log("PASS: 80 cases accounted for, every finite interval cross-checked")
        manifest.update(status="SUCCESS",stage="completed",exit_code=0,verified=True,
                        fresh_physical=totals["total_new_checks"])
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        manifest.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        manifest.update(finished_at=now().isoformat(),outputs=outputs(out))
        write(out/"manifest.json",manifest,"w")


if __name__=="__main__":
    main()
