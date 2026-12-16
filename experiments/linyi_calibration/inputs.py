"""Construct the prospective booking and capacity model from the sealed development stream."""
import sys
from .archive import DESIGN, Run, check, dump, read, canonical
from . import flow
from .evidence import DATA

def build(bills,stream,legacy):
    config=flow.calibration(bills,stream,legacy)
    truck,=[t for t in legacy["fleet"] if t["code"]=="CONTRACT_17500"]
    keys={x["id"]:i for i,x in enumerate(bills)}
    # Do not give the scheduler the post hoc road delays or personal identifiers.
    templates=[dict({k:x[k] for k in ("stop","pieces","kind","netFreightFen","hard")},
                    units=x["units"] if x["bulk"] else []) for x in bills]
    model=dict(scenarios=[flow.scenario(bills,config,a) for a in DESIGN["scenarios"]],
               rules=flow.runtime(),truck=truck,templates=templates,
               stream=[[s["arrival_s"],keys[s["base"]]] for s in stream])
    return model,config

def window(origin,days,identifiers=None):
    check(days in DESIGN["days"],"window")
    ids=identifiers or (["BASE","BUY","MIX"] if days==7 else ["BUY","MIX"])
    arms=[a for a in origin["scenarios"] if a["id"] in ids]
    check([a["id"] for a in arms]==ids,"window order")
    return dict(origin,scenarios=arms,horizon=days*86400,stream=[x for x in origin["stream"] if x[0]<days*86400])

def run(profiles):
    with Run("inputs",f"inputs {profiles}",["inputs.py","flow.py","pack.py","events.md","evidence.py"],
             profiles=profiles,inputs=DATA) as r:
        _,v,_=r.anchor(DATA,["model.json","orders.json","economics.json"])
        _,k,_=r.source(profiles,"profiles",["proposals.json"])
        r.note("Size roles from 7-day operations, not realized dispatches")
        b=read(k/"proposals.json")
        model,config=build(b,read(v/"orders.json"),read(v/"model.json"))
        dump(r.private/"model.json",model,True)
        dump(r.out/"capacity.json",config)
        dump(r.out/"windows.json",{str(d):dict(n=len(window(model,d)["stream"]),
             sha256=canonical(window(model,d)),arms=[i["id"] for i in window(model,d)["scenarios"]]) for d in DESIGN["days"]})
        r.note("Self-contained input sealed")

if __name__=="__main__":
    run(sys.argv[1])
