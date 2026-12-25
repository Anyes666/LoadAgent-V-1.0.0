"""Read only the old 10-kind development panel. Do not open the reserved rows."""
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from experiments.linyi_public_fifo.inputs import ROOT,digest,read,require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_six_recheck.journal import read_trace
from experiments.linyi_transfer import run as prev, inputs
from experiments.linyi_rolling_v1.run import input_panel
from .library import Library
from .frontier import MODES

HERE=Path(__file__).resolve().parent
CONFIG="68d1a49eb94d33ee40553525f66ff80640fbdd9b77af5a202b98ffa9f6a43a1e"


def pin():
    require(digest(HERE/"design.json")==CONFIG,"changed offline design")
    cfg=read(HERE/"design.json")
    require(cfg["modes"]==list(MODES) and digest(HERE/"protocol.md")==cfg["protocol_sha256"],"protocol")
    ref=prev.BASE/cfg["development"]
    require(digest(ref/"manifest.json")==cfg["development_sha256"],"changed prior development")
    approved=prev.approved(cfg["development"],"dev",prev.sources())
    old=ROOT/cfg["previous_checks"]
    require(all(digest(old/n)==v for n,v in cfg["proof_hashes"].items()) and
            read(old/"checked.json")["input_run"]==cfg["development_sha256"],"derived evidence changed")
    dev,raw=inputs.pin()
    book={}
    panel,_,_,_,budget=input_panel(raw,book)
    require(book==approved["data_hash"]["archived_clocks"] and asdict(budget)==cfg["budget"] and
            raw["clock"]==approved["parameters"]["clock"],"input mismatch")
    bounds=read(old/"bounds.json")
    ledger=read(old/"carriers.json")
    require(set(panel)==set(bounds)==set(ledger),"unpaired inputs")
    n=cfg["known_counts"]
    files={k[:-1] for k in panel}
    whole=[k for k in panel if ledger[k]["methods"][cfg["reference"]]["full"]]
    require(len(panel)==n["total"] and len(whole)==n["ref_complete"] and
            len({k[:-1] for k in whole})==n["full_files"] and
            sum(ledger[k]["methods"][cfg["reference"]]["trips"] for k in whole)==n["original_complete_trips"],
            "unexpected baseline")
    for k,x in ledger.items():
        require(all(m["full"]==(k in whole) for m in x["methods"].values())
                and (bounds[k]["conflict"]=="NONE")== (k in whole),"scope drift")
    require(all(panel[f+"A"][0]==panel[f+"B"][0] for f in files),"different shipment between clocks")
    refs={a:((ROOT/dev["base_run"]).parent if a in ("G1","E1") else ref/"bt10") for a in cfg["arms"]}
    return cfg,panel,raw["clock"],budget,ledger,bounds,refs,book


def rebuild_baseline(case,scans,clock,record):
    """Rebuild the R benchmark using every recorded box and exit."""
    free=0
    left=list(range(1,len(scans)+1))
    exits=[None]*len(scans)
    trips=0
    for k,e in enumerate(record["timeline"]):
        group=e["sent"]
        require(k==e["slot"],"reference slot")
        if not group:
            continue
        require(group==sorted(set(group)) and left and group[0]==left[0] and
                set(group)<=set(left[:len(group)+1]),"reference queue")
        time=k*clock["step"]
        require(all(scans[i-1]+clock["ready"]<=time for i in group),"reference readiness")
        free=max(free,time+clock["response"]+clock["gate"])+clock["work"]+clock["each"]*sum(
             case.ledger[i][0] for i in group)
        require(free==e["exit"] and all(free<=scans[i-1]+clock["due"] for i in group),
                "invalid recorded exit")
        trips+=1
        for i in group:
            exits[i-1]=free
            left.remove(i)
    require(trips==record["trips"] and trips<=case.count and left==record["left"] and
            bool(left)!=record["full"],"reference service")
    if not left:
        require(sum(exits)-sum(scans)==record["ticket_seconds"],"benchmark waiting")
    return tuple(exits)


def acquire(number,src):
    cfg,panel,c,budget,ledger,bounds,refs,book=src
    case=panel[number+"A"][0]
    lib=Library(case)
    bases={}
    for suffix in ("A","B"):
        key=number+suffix
        _,scans,days=panel[key]
        record=ledger[key]["methods"][cfg["reference"]]
        exits=rebuild_baseline(case,scans,c,record)
        if record["full"]:
            bases[key]=(scans,days,exits,record["trips"])
            for arm,target in refs.items():
                events,queries=read_trace(target,key,arm,scans,c["step"])
                for j,q in enumerate(queries):
                    lib.add(q["tickets"],q["result"],[key,arm,j])
                if arm==cfg["reference"]:
                    require(len(events)==len(record["timeline"]) and
                            all((x["slot"],x["sent"],x.get("exit"))==(y["slot"],y["sent"],y["exit"])
                                for x,y in zip(events,record["timeline"])),"reference not original")
                    for e in events:
                        if e["sent"]:
                            check_layout(case,e["sent"],e["layout"])
    require(len(bases) in (0,2),"one-sided completeness")
    if bases:
        lib.index()
        for k in bases:
            require(all(lib.classify(tuple(e["sent"]))==1 for e in ledger[k]["methods"][cfg["reference"]]["timeline"]
                        if e["sent"]),"reference certificate lost")
    return lib,bases


def extract_failures(src):
    """Keep all 40 cases previously certified impossible. Do not count savings."""
    cfg,panel,c,b,ledger,bounds,refs,book=src
    results={}
    for key,cert in sorted(bounds.items()):
        m=ledger[key]["methods"][cfg["reference"]]
        if m["full"]:
            continue
        case,scans,_=panel[key]
        rebuild_baseline(case,scans,c,m)
        require(cert["lower"] is None and cert["upper"] is None and cert["conflict"]!="NONE",
                "prior conflict required")
        results[key]=dict(status="PRIOR_INFEASIBLE",reason=cert["conflict"],quota=case.count,
                          impossible_tickets=cert["impossible_tickets"],window=cert["window_conflict"],
                          reference_trips=m["trips"],left=m["left"],left_boxes=m["left_boxes"])
    return results
