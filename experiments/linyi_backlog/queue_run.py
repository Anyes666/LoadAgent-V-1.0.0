"""Retrospective BL-Q check. Reconcile BL-1 before comparing one isolated change."""
from pathlib import Path
import json
import platform
import shutil
import traceback

from experiments.linyi_single_lane.run import git, hashes, now
from experiments.linyi_single_lane.source import ROOT, PRIVATE, check, read, sha
from experiments.linyi_single_lane.analysis import save, sheet
from .calendar import byday,paired
from .queue_review import audit_slots,calculator,history_partition,trial,waiting

HERE=Path(__file__).resolve().parent


def reconcile(out,private,stored,first,s,cfg,note):
    totals=dict(traces=0,trips=0,lifts=0,entries=0)
    scores={}
    for key in cfg["sensitivity"]:
        rows=read(first/(key+".json"))["goods"]
        verify,models=calculator(rows,s)
        ref=read(stored/(key+"_H4.json"))
        baseline=ref["ledger"]
        for path in sorted(stored.glob(key+"_*.json")):
            prev=read(path)
            source=ref["record"]["trips"] if prev["record"]["policy"]=="fixed" else None
            score,ledger=verify(prev["record"],source)
            check(all(prev["score"][k]==v for k,v in score.items()),"original total")
            check(all(all(p[k]==v for k,v in q.items()) for p,q in zip(prev["ledger"],ledger,strict=True)),"ticket")
            totals["traces"]+=1
            totals["trips"]+=score["trips"]
            totals["lifts"]+=score["lifts"]
            totals["entries"]+=len(ledger)
        note(key+" prior traces verified.")
        record=trial(rows,s)
        score,ledger=verify(record)
        counts=paired(baseline,ledger)
        totals["traces"]+=1
        totals["trips"]+=score["trips"]
        totals["lifts"]+=score["lifts"]
        totals["entries"]+=len(ledger)
        scores[key]=dict(trial=score,change=counts,passes=len(record["passes"]),
                         protected_heads=len({z["protected"] for z in record["passes"]}))
        save(private/(key+"_pass.json"),dict(record=record,score=score,ledger=ledger))
        if key=="D2":
            different,detail=history_partition(rows,read(stored/"历史批次对应.json"))
            save(private/"历史占地分项.json",detail)
            statuses={}
            for policy in ("H4","H1","H4F5","H1F5","pass"):
                if policy=="pass":
                    t,b=record["trips"],ledger
                else:
                    orig=read(stored/(key+"_"+policy+".json"))
                    t,b=orig["record"]["trips"],orig["ledger"]
                periods,heads=waiting(rows,t,b,models)
                if policy=="pass":
                    sheet(out/"补充结存.csv",byday(rows,b,record["unresolved"]))
                else:
                    slots,idle=audit_slots(rows,t,b,orig["record"]["step"],models)
                    periods.update(slots)
                    save(private/(policy+"_idle.json"),idle)
                statuses[policy]=periods
                save(private/(policy+"_events.json"),heads)
        note(key+" 4h short-truck check complete.")
    check(totals["traces"]==17 and totals["entries"]==17*662,"trace count")
    save(out/"summary.json",dict(scores=scores,verified=totals,exposures=statuses,partition=different))


def main():
    cfg=read(HERE/"queue.json")
    check(Path.cwd()==ROOT and cfg["step"]==14400 and cfg["ready"]==1800 and cfg["allow_pass"]==1
          and cfg["no_fill"] and not cfg["new_trucks"],"scope")
    parent=ROOT/"artifacts/linyi_backlog"/cfg["parent"]
    check(sha(parent/"manifest.json")==cfg["parent_hash"],"reference")
    base=read(parent/"manifest.json")
    start=now()
    rid=start.strftime("RUN_%Y%m%d_%H%M%S_queue")
    out=parent.parent/rid
    private=PRIVATE/"LoadAgent_单专线积压核查_DEV"/rid
    stored=ROOT.parent/base["private_output"]
    m=dict(run_id=rid,started_at=start.isoformat(),status="PARTIAL",stage="snapshot",exit_code=None,
           mode="POSTHOC_QUEUE_DIAGNOSIS",git_commit=git("rev-parse","HEAD"),
           git_dirty=bool(git("status","--porcelain")),git_branch=git("branch","--show-current"),
           config_hash=sha(HERE/"queue.json"),data_hash={},algorithm_version=cfg["version"],
           strategy_id="FIFO_ONE_LONG_ONLY_AT_FRONT",strategy_version=cfg["version"],
           business_rules=base["business_rules"],resources=base["resources"],parameters=cfg,
           random_seed=None,solver="none, deterministic",private_output=private.relative_to(ROOT.parent).as_posix(),
           command="python -B -S -X utf8 -m experiments.linyi_backlog.queue_run",cwd=str(ROOT),
           environment=dict(os=platform.platform(),python=platform.python_version(),deps="stdlib"))
    out.mkdir(parents=True)
    def note(line):
        with (out/"run.log").open("a",encoding="utf-8") as f:
            f.write(now().isoformat()+" "+line+"\n")
        print(line,flush=True)

    def checkpoint():
        (out/"manifest.json").write_text(json.dumps(m,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

    made=False
    try:
        note(rid)
        checkpoint()
        private.mkdir(parents=True)
        made=True
        check(base["status"]=="SUCCESS" and hashes(stored)==base["private_hashes"] and
              all(sha(parent/k)==v for k,v in base["outputs"].items()),"parent files")
        src=out/"source"
        for p in [ROOT/k for k in base["source_hashes"]]+list(HERE.glob("queue*"))+[ROOT/"tests/test_linyi_queue_check.py"]:
            dst=src/p.relative_to(ROOT)
            dst.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(p,dst)
        m["source_hashes"]=hashes(src)
        check(all(m["source_hashes"][k]==v for k,v in base["source_hashes"].items()),"source drift")
        data=m["data_hash"]
        data.update({k:base["data_hash"][k] for k in ["B.json","D2.json","D3.json"]})
        first=(ROOT.parent/data["D2.json"]["reference"]).parent
        for p in [parent/"manifest.json",parent/"settings.json",*stored.glob("*.json")]:
            data[p.name]=dict(reference=p.relative_to(ROOT.parent).as_posix(),sha256=sha(p))
        check(all(sha(ROOT.parent/e["reference"])==e["sha256"] for e in data.values()),"inputs")
        save(out/"settings.json",read(parent/"settings.json"))
        save(out/"queue.json",cfg)
        m["stage"]="reconcile and examine"
        checkpoint()
        reconcile(out,private,stored,first,read(parent/"settings.json"),cfg,note)
        m["stage"]="integrity"
        check(all(sha(ROOT/k)==v for k,v in m["source_hashes"].items()) and hashes(stored)==base["private_hashes"]
              and all(sha(ROOT.parent/e["reference"])==e["sha256"] for e in data.values()),"input changed")
        m.update(status="SUCCESS",stage="complete",exit_code=0)
        note("Post-hoc checks only. Original scope and no-go status retained.")
    except Exception as exc:
        m.update(status="FAILED",exit_code=1,error=type(exc).__name__,missing="remaining checks")
        note("failure "+m["stage"]+" "+type(exc).__name__)
        if made:
            (private/"error.log").write_text(traceback.format_exc(),encoding="utf-8")
        raise
    finally:
        m.update(finished_at=now().isoformat(),private_hashes=hashes(private) if made else {},
                 outputs={p.name:sha(p) for p in out.iterdir() if p.is_file() and p.name!="manifest.json"})
        checkpoint()


if __name__=="__main__":
    main()
