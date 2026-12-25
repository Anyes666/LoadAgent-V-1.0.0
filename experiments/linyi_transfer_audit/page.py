"""Build a standalone, offline case viewer from sanitized proof summaries."""
from pathlib import Path
from collections import Counter
import argparse
import json
from tempfile import TemporaryDirectory

from experiments.linyi_public_fifo.inputs import ROOT, read, require
from experiments.linyi_public_fifo.run import files
from experiments.linyi_six_recheck.journal import read_trace
from experiments.linyi_transfer import run
from .summary import overview
from .reconcile import METHODS

HERE=Path(__file__).resolve().parent


def example(pilot):
    demos={}
    ref=read(pilot/"hands/scores.json")
    for name in ("pair_quiet","pair_wave"):
        data={}
        for a in ("G1","G2"):
            events,_=read_trace(pilot/"hands",name,a)
            loads=[x["sent"] for x in events if x["sent"]]
            top=ref[name][a]
            require(len(loads)==top["trips"] and loads[0]==top["first"],"toy mismatch")
            data[a]=dict(loads=loads,left=top["unsent"])
        demos[name]=data
    return demos


def validate_rows(rows, reports):
    traces=boxes=decisions=0
    for n,panel in rows.items():
        movement={}
        for k,r in panel.items():
            require(r["types"]==int(n) and set(r["methods"])==set(METHODS),"wrong type or missing arm")
            for a,m in r["methods"].items():
                traces+=1
                require(len(m["timeline"])=={"A":24,"B":30}[k[-1]],"wrong horizon")
                orders=set()
                nb=0
                for i,e in enumerate(m["timeline"]):
                    decisions+=1
                    require(i==e["slot"] and len(e["layout"])==e["boxes"] and
                            {p[0] for p in e["layout"]}==set(e["sent"]) and not orders.intersection(e["sent"]),
                            "displayed shipment integrity")
                    require(sum(p[4]*p[5] for p in e["layout"] if p[3]==0)==e["floor"] and
                            sum(p[4]*p[5]*p[6] for p in e["layout"])==e["volume"],"display area or volume")
                    nb+=e["boxes"]
                    orders.update(e["sent"])
                boxes+=nb
                require(nb==m["boxes"] and nb+m["left_boxes"]==400 and len(orders)+len(m["left"])==60,
                        "displayed cargo balance")
            for pair,p in reports[n]["all"].items():
                if pair in ("four","five"):
                    continue
                u,v=pair.split("_")
                def actions(arm):
                    return [(e["status"],e["sent"],e["exit"]) for e in r["methods"][arm]["timeline"]]
                require((actions(u)!=actions(v))==(k in p["differences"]),"different UI comparison")
                totals=movement.setdefault(pair,Counter())
                if all(r["methods"][m]["full"] for m in (u,v)):
                    def leaves(m):
                        return {ticket:e["exit"] for e in r["methods"][m]["timeline"] for ticket in e["sent"]}
                    x,y=leaves(u),leaves(v)
                    require(set(x)==set(y)==set(range(1,61)),"mismatched tickets")
                    delta=[y[i]-x[i] for i in x]
                    require(sum(delta)==r["methods"][v]["ticket_seconds"]-r["methods"][u]["ticket_seconds"],
                            "exit difference vs. wait difference")
                    totals.update("earlier" if d<0 else "later" if d>0 else "same" for d in delta)
                    totals["later_at_least_4h"]+=sum(t>=14400 for t in delta)
                    totals["max_postponement_s"]=max(totals["max_postponement_s"],max(delta))
        for pair,totals in movement.items():
            moves=reports[n]["all"][pair]["moves"]
            require(all(totals[k]==v for k,v in moves.items() if v is not None),"displayed time shifts")
    return dict(traces=traces,decisions=decisions,boxes=boxes)


def build(pilot, sources, raw, target):
    target.mkdir()
    reports=overview(raw,sources,target)
    rows={str(n):read(raw/f"bt{n}"/"carriers.json") for n in sources}
    valid=validate_rows(rows,reports)
    data=dict(reports=reports,rows=rows,names=METHODS,examples=example(pilot))
    html=(HERE/"review.html").read_text(encoding="utf8")
    js=(HERE/"review.js").read_text(encoding="utf8")
    packed=json.dumps(data,separators=(",",":"),ensure_ascii=False,allow_nan=False).replace("<","\\u003c")
    require(json.loads(packed)==data and html.count("__DATA__")==html.count("__LOGIC__")==1,"invalid page data")
    (target/"逐班发车与装车核查.html").write_text(html.replace("__LOGIC__",js).replace("__DATA__",packed),encoding="utf8")
    print("Page data matched",valid)


if __name__=="__main__":
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("pilot")
    a.add_argument("dev")
    a.add_argument("raw",type=Path)
    a.add_argument("target",type=Path)
    a.add_argument("--transfer")
    a.add_argument("--verify",action="store_true")
    p=a.parse_args()
    frozen=run.sources()
    run.approved(p.pilot,"pilot",frozen)
    d=run.approved(p.dev,"dev",frozen)
    require(d["previous"]==p.pilot,"pilot relationship")
    paths={10:run.BASE/p.dev}
    if p.transfer:
        trial=run.approved(p.transfer,"transfer",frozen)
        require(trial["previous"]==p.dev,"transfer relationship")
        paths.update({n:run.BASE/p.transfer for n in (3,100)})
    if p.verify:
        with TemporaryDirectory() as other:
            folder=Path(other)/"rebuild"
            build(run.BASE/p.pilot,paths,p.raw,folder)
            require(files(p.target)==files(folder),"page rebuild mismatch")
    else:
        build(run.BASE/p.pilot,paths,p.raw,p.target)
