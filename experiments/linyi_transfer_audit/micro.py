"""Paired speed check on recorded synthetic states only, never the holdout.

This is a unit-level timing check. It never calls simulate, changes an action,
updates a policy or uses an enterprise profile. A changed release is a failure.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import shutil
from statistics import median
from time import perf_counter_ns, process_time_ns
import traceback

from experiments.linyi_joint_check.policy import Ticket, ids
from experiments.linyi_rolling_v1.policy import State
from experiments.linyi_transfer.hands import examples
from experiments.linyi_six_recheck.journal import read_trace
from experiments.linyi_transfer import run
from experiments.linyi_transfer.policy import Dispatch
from experiments.linyi_public_fifo.inputs import ROOT, require, read, digest
from experiments.linyi_public_fifo.run import write, files, git, now
from .pruning import LeanDispatch

BASE=ROOT/"artifacts"/"linyi_transfer_audit"
HERE=Path(__file__).resolve().parent
VERSION="LY-TRANSFER-CHECK-1.0"
COMMAND="python -B -X utf8 -m experiments.linyi_transfer_audit.micro "
PROTOCOL=dict(dataset="all G2/E2 exchange opportunities in the original 28 synthetic cases",
    phases=["warmup","AB","BA","AB","BA","AB","BA"],warmup_order="BA",
    A="Dispatch",B="LeanDispatch",cache="no across-call cache",primary="median paired saving, elapsed",
    intervals="sum nanoseconds inside _exchange per round including pruning, operands and solver, no disk",
    secondary="process time and original-order totals",data_access="synthetic pilot hands only",
    cap=128,failure="any mismatch of selected index, ticket list, slot or placement")


def fixtures(pilot,c):
    cases=examples()
    require(len(cases)==28,"only the existing 28 examples")
    for name,(case,scans) in sorted(cases.items()):
        for arm in ("G2","E2"):
            es,_=read_trace(pilot/"hands",name,arm)
            queue,waited=[],set()
            free=seen=peak=0
            left=case.count
            for event in es:
                t=event["slot"]*c["step"]
                while seen<len(scans) and scans[seen]<=t:
                    seen+=1
                    queue.append(Ticket(seen,scans[seen-1],case.customers[seen],*case.ledger[seen]))
                if event["exchange"]["trials"]:
                    require(left==event["budget"] and len(queue)==event["ready"]+event["pending"],
                            "recreate state")
                    st=State(tuple(queue),t,left,free,frozenset(waited),peak)
                    yield name,arm,case,st,event
                if event["sent"]:
                    sent=set(event["sent"])
                    left-=1
                    free=event["exit"]
                    peak=max(peak,max(free-j.scan for j in queue if j.number in sent))
                    queue=[j for j in queue if j.number not in sent]
                elif event["action"]=="WAIT":
                    waited.add(event["head"])


def execute(one, variant, clock):
    name,arm,case,st,event=one
    b=event["base"]
    cls=Dispatch if variant=="A" else LeanDispatch
    driver=cls(arm,case.vehicle,case.kinds,clock,lambda *_:None,cap=PROTOCOL["cap"])
    x=dict(reason="BASE",trials=[],chosen=0,meter={})
    counts=Counter()
    p0=process_time_ns()
    t0=perf_counter_ns()
    result=driver._exchange(st,b,x,counts)
    wall=perf_counter_ns()-t0
    cpu=process_time_ns()-p0
    if result is None:
        chosen,layout,departure=b["sent"],b["layout"],b["exit"]
    else:
        chosen=list(ids(result[0]))
        layout=json.loads(json.dumps(result[1].layout))
        departure=driver.base._exit(st,result[0])
    ref=event["exchange"]
    require((chosen,layout,departure,x["chosen"])==
            (event["sent"],event["layout"],event["exit"],ref["chosen"]), "changed shipment")
    before=ref["meter"].get("checks",0)
    if variant=="A":
        require(x["trials"]==ref["trials"] and counts["checks"]==before, "anchor mismatch")
    else:
        require(counts["checks"]<=before, "added check")
    return dict(name=name,arm=arm,slot=event["slot"],variant=variant,wall_ns=wall,cpu_ns=cpu,
                checks=counts["checks"],release=chosen,chosen=x["chosen"],reason=x["reason"])


def summarize(rows):
    times=defaultdict(Counter)
    units={}
    tasks=defaultdict(list)
    for e in rows:
        require(0<=e["phase"]<len(PROTOCOL["phases"]) and e["wall_ns"]>0 and e["cpu_ns"]>=0,"invalid clock")
        k=(e["name"],e["arm"],e["slot"],e["variant"])
        tasks[(e["phase"],*k[:3])].append(e["variant"])
        same=(e["release"],e["chosen"],e["checks"],e["reason"])
        require(units.setdefault(k,same)==same, "different repetitions")
        times[e["phase"],e["variant"]].update({f:e[f] for f in ("checks","wall_ns","cpu_ns")})
    require(len(units)>0 and len(rows)==len(units)*len(PROTOCOL["phases"]),"timing coverage")
    for (n,*_),order in tasks.items():
        require("".join(order)==(PROTOCOL["phases"][n] if n else PROTOCOL["warmup_order"]),
                "unbalanced order")
    report={"states":len(units)//2,"warmup_excluded":True,"timed_rounds":len(PROTOCOL["phases"])-1}
    rounded=[]
    for n,order in enumerate(PROTOCOL["phases"][1:],1):
        a,b=times[n,"A"],times[n,"B"]
        require(a["wall_ns"]>0 and b["wall_ns"]>0,"invalid clock")
        rounded.append(dict(round=n,order=order,A=dict(a),B=dict(b),
                            saved=1-b["wall_ns"]/a["wall_ns"]))
    report.update(rounds=rounded,median_A_ms=median(x["A"]["wall_ns"] for x in rounded)/1e6,
                  median_B_ms=median(x["B"]["wall_ns"] for x in rounded)/1e6,
                  median_paired_saving=median(x["saved"] for x in rounded),
                  faster_rounds=sum(x["saved"]>0 for x in rounded))
    return report


def identity():
    src=run.sources()
    for f in ("__init__.py","pruning.py","micro.py"):
        p=HERE/f
        src[p.relative_to(ROOT).as_posix()]=digest(p)
    return src


def verify(target,pilot):
    m=read(target/"manifest.json")
    require(m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0 and
            m["source_hashes"]==identity()==files(target/"source"),"changed micro source")
    require(m["data_hash"]=={"pilot":digest(pilot/"manifest.json"),"hands":files(pilot/"hands")}
            and m["config_hash"]==digest(target/"config.json")
            and read(target/"config.json")["method"]==PROTOCOL,"input changed")
    require(m["outputs"]=={k:v for k,v in files(target).items() if k!="manifest.json"},"micro hashes")
    rows=[json.loads(x) for x in (target/"observations.jsonl").read_text(encoding="utf-8").splitlines()]
    require(read(target/"summary.json")==summarize(rows),"timing reconstruction")
    checked={(k,a,e["slot"]):(e["sent"],e["exchange"]["chosen"]) for k,a,_,_,e in
             fixtures(pilot,read(target/"config.json")["clock"])}
    expected=Counter((i,k,a,n,v) for k,a,n in checked for v in ("A","B")
                     for i in range(len(PROTOCOL["phases"])))
    require(Counter((r["phase"],r["name"],r["arm"],r["slot"],r["variant"]) for r in rows)==expected
            and all(checked[r["name"],r["arm"],r["slot"]]==(r["release"],r["chosen"]) for r in rows),
            "synthetic coverage")
    return len(checked)


def run_check(pilot,source):
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_micro")
    dest=BASE/key
    dest.mkdir(parents=True)
    print(key,flush=True)
    clock={k:source["parameters"]["clock"][k] for k in ("ready","step","due","response","gate","work","each")}
    write(dest/"config.json",dict(method=PROTOCOL,clock=clock,solver=source["solver"]))
    m=dict(run_id=key,mode="synthetic_function_timing_only",started_at=start.isoformat(),status="PARTIAL",
           command=COMMAND+pilot.name,cwd=str(ROOT),algorithm_version=VERSION,
           strategy_id=["G2","E2"],strategy_version=source["strategy_version"],business_rules=source["business_rules"],
           supply="original hand cases",environment=source["environment"],random_seed=0,solver=source["solver"],
           git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),source_hashes=identity(),stage="prepare",
           data_hash={"pilot":digest(pilot/"manifest.json"),"hands":files(pilot/"hands")},
           config_hash=digest(dest/"config.json"),verified=False,exit_code=None)
    write(dest/"manifest.json",m)
    try:
        from dataclasses import asdict
        from experiments.linyi_loading_check.checker import Budget
        import platform
        import ortools
        require(asdict(Budget())==source["parameters"]["budget"] and
                source["environment"]["python"]==platform.python_version() and
                source["environment"]["ortools"]==ortools.__version__,"solver drift")
        for rel in m["source_hashes"]:
            copy=dest/"source"/rel
            copy.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/rel,copy)
        require(files(dest/"source")==m["source_hashes"],"snapshot")
        units=list(fixtures(pilot,clock))
        m["stage"]="timing"
        rows=[]
        with (dest/"observations.jsonl").open("x",encoding="utf-8",newline="\n") as out:
            for stage,phase in enumerate(PROTOCOL["phases"]):
                order=PROTOCOL["warmup_order"] if stage==0 else phase
                for q in units:
                    for v in order:
                        item=dict(phase=stage,**execute(q,v,clock))
                        rows.append(item)
                        out.write(json.dumps(item)+"\n")
                out.flush()
        m["stage"]="validate"
        summary=summarize(rows)
        write(dest/"summary.json",summary)
        require(identity()==m["source_hashes"] and files(pilot/"hands")==m["data_hash"]["hands"],"source drift")
        m.update(stage="verified",status="SUCCESS",exit_code=0,verified=True)
    except BaseException:
        (dest/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),
                 outputs={k:v for k,v in files(dest).items() if k!="manifest.json"})
        write(dest/"manifest.json",m,"w")
    print("Audited",verify(dest,pilot),"synthetic calls per repetition")
    print({k:v for k,v in summary.items() if k!="rounds"})


if __name__=="__main__":
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("pilot")
    a.add_argument("--verify")
    args=a.parse_args()
    header=run.approved(args.pilot,"pilot",run.sources())
    origin=run.BASE/args.pilot
    if args.verify:
        require(Path(args.verify).name==args.verify and args.verify.startswith("RUN_"),"directory")
        print("Matched",verify(BASE/args.verify,origin),"synthetic states")
    else:
        run_check(origin,header)
