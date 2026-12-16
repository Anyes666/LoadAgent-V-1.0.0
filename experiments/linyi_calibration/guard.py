"""Keep D1 unchanged. Verify what remains if the 17.5 m research envelope is unavailable."""
from collections import defaultdict
from math import prod
import sys
from experiments.linyi_continuous import loading
from experiments.linyi_service.strip import GAP, END
from . import departure, corridor, native
from .archive import Run,DESIGN,check,dump,read,parent,base
from .evidence import DATA

def necessary(bills,truck):
    """If omitting one ticket loses the entire group's threshold, any passing subset must contain it."""
    need=truck["cost_fen"]+DESIGN["target_fen"]
    by=defaultdict(list)
    for b in bills:
        if b["bulk"]:
            check(type(b["netFreightFen"]) is int and b["netFreightFen"]>=0,"negative or invalid fare")
            by[b["lane"]].append(b)
    length=truck["mm"][0]-2*END+GAP
    width=truck["door_mm"][0]-GAP
    result=[]
    for group in by.values():
        net=sum(x["netFreightFen"] for x in group)
        required=[x for x in group if net-x["netFreightFen"]<need] if net>=need else []
        units=[u for x in required for u in x["units"]]
        area=sum((u["mm"][0]+GAP)*(u["mm"][1]+GAP) for u in units)
        weight=sum(u["grossG"] for u in units)
        volume=sum(prod(u["mm"]) for u in units)
        result.append(dict(below=net<need,required=len(required),units=len(units),area=area,
             grossG=weight,cube=volume,impossible=(net<need or area>length*width or
                weight>truck["payload_g"] or volume>truck["limit_mm3"])))
    return dict(lanes=len(result),costFen=truck["cost_fen"],requiredRevenueFen=need,
        belowTotal=sum(t["below"] for t in result),mandatorySets=[x for x in result if not x["below"]],
        areaLimit=length*width,massLimit=truck["payload_g"],cubeLimit=truck["limit_mm3"],
        excluded=sum(x["impossible"] for x in result),allExcluded=all(x["impossible"] for x in result))

def fleet(r):
    p,_,m=base.parent(DATA)
    return read(r.pin("fleet",p/"vehicles.json",m["outputs"]["vehicles.json"]))["templates"]

def model(data,trucks,d):
    selected,=[t for t in trucks if t["code"]=="CONTRACT_13000"]
    x=corridor.window(data,d)
    check(selected["cost_fen"]==730000,"reference")
    return dict(x,truck=selected,
          scenarios=[dict(a,name="13 米 · "+a["name"]) for a in x["scenarios"] if a["id"] in ("RECT","SQ")])

def run(lots_id,origin,d):
    with Run("guard",f"guard {lots_id} {origin} {d}",departure.DEPS+["guard.py"],
             inputs=lots_id,days=d,comparison=origin) as r:
        r.anchor(DATA)
        _,v,_=r.source(lots_id,"lots",["model.json","variants.json"])
        p,_,_=r.source(origin,"departure",["engine.json"])
        check(read(p/"engine.json")["days"]==d and read(p/"engine.json")["inputs"]==lots_id,"control")
        trucks=fleet(r)
        info=model(read(v/"model.json"),trucks,d)
        bounds={}
        for key,rows in read(v/"variants.json").items():
            check(all(loading.plan([b],info["truck"]) for b in rows if b["bulk"]),"solo carrier mismatch")
            bounds[key]={f["model"]:necessary(rows,f) for f in trucks if f["source"]=="CONTRACT"}
        dump(r.out/"necessary.json",bounds)
        native.execute(r,info,dict(inputs=lots_id,days=d,experiment="D1-13"),departure.source())
    native.close_session(parent(r.out.name,"guard",True)[1])

if __name__=="__main__":
    run(*sys.argv[1:3],int(sys.argv[3]))
