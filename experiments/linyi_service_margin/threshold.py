"""Cross-check a minimum delay requirement using explicit deadline perturbations."""
from experiments.linyi_public_fifo.inputs import read,require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_frontier.frontier import Graph,Scenario,inspect
from experiments.linyi_frontier.evidence import acquire
from . import delay
from .diagnose import path
import json


def evidence(f,src,original,tiling):
    lib,bases=acquire(f,src)
    for line in (original/"files"/(f+".jsonl")).read_text(encoding="utf8").splitlines():
        z=json.loads(line)
        lib.add(tuple(z["tickets"]),z["result"],["new",z["index"]])
    lib.index()
    for name,data in read(tiling/"selection.json").items():
        if data["file"]!=f:
            continue
        saved=read(tiling/"placements"/(name+".json"))
        group=tuple(data["group"])
        require(saved["group"]==list(group) and saved["key"]==name and lib.necessary(group),"source mismatch")
        if saved["used"]:
            layout=saved["layout"]
            check_layout(lib.case,group,layout)
            lib.positive.setdefault(lib.signature(group),(group,["tiling",name],layout))
    lib.index()
    return lib,bases


def limits(scans,reference,c,cap,same_slot):
    require(cap>=0 and c["due"]==48*3600,"protection")
    peak=max(t-s for t,s in zip(reference,scans,strict=True))
    return tuple(min(t+cap,s+peak,(t//c["step"]+1)*c["step"]-1 if same_slot else s+c["due"])
                 for s,t in zip(scans,reference))


def smallest(feasible,T,step):
    """Check the exact previous second as well as the discrete lattice."""
    require(0<step<=T and not T%step,"quantum")
    if not feasible(T):
        return None
    lo,hi=-1,T//step
    while hi-lo>1:
        m=(lo+hi)//2
        if feasible(m*step):
            hi=m
        else:
            lo=m
    best=hi*step
    require(feasible(best) and (best==0 or not feasible(best-1)),"threshold predecessor")
    return best


def threshold(lib,base,c,goal,same_slot,certified):
    scans,days,reference,trips=base
    graph=Graph(lib.case,c,lib.necessary)
    marks=graph.physical(lib)
    side="certified" if certified else "optimistic"
    costs={}

    def at(d):
        if d not in costs:
            view=Scenario(graph,scans,days,c,limits(scans,reference,c,d,same_slot))
            costs[d]=view.solve(marks,side)
        return costs[d]

    def feasible(d):
        p=at(d)
        return p is not None and p.cost[0]<=goal

    T=c["step"]
    require(T==14400 and c["each"]==30 and 1<=goal<trips,"target")
    seconds=smallest(feasible,T,c["each"])
    other=delay.solve(lib.case,scans,days,c,reference,lib.classify,goal,same_slot,certified)
    require((seconds is None)==(other is None),"minimax availability")

    def check(p,d):
        require(p.cost[0]<=goal and all(lib.classify(g)>=(1 if certified else 0) for _,g in p.loads),
                "class or target")
        coords={g:lib.proof(g) for _,g in p.loads} if certified else None
        ex=inspect(lib.case,scans,days,c,limits(scans,reference,c,d,same_slot),p,coords)
        changes=[t-b for t,b in zip(ex,reference,strict=True)]
        require(max([0,*changes])==d,"threshold not attained")
        return dict(delta_s=d,trips=p.cost[0],total_wait_s=p.cost[1],
            saved_ticket_s=sum(reference)-sum(ex),later=sum(v>0 for v in changes),
            latest=[i for i,v in enumerate(changes,1) if d>0 and v==d],
            moved_later=sum(t//T>b//T for t,b in zip(ex,reference)),
            loads=[dict(slot=k,tickets=list(g)) for k,g in p.loads],
            missing=[list(g) for _,g in p.loads if lib.classify(g)!=1],
            proofs=[dict(tickets=list(g),**v) for g,v in coords.items()] if coords else None)
    best=alt=None
    if seconds is not None:
        require(other["delta_s"]==seconds,"minimax mismatch")
        best=check(at(seconds),seconds)
        alt=check(path(other),seconds)
        require(at(seconds).cost<=path(other).cost,"wrong secondary objective")
    history=[dict(cap_s=d,objective=list(p.cost) if p else None,missing=[list(g) for g in p.missing] if p else [])
             for d,p in sorted(costs.items())]
    return dict(target=goal,same_slot=same_slot,certified=certified,best=best,independent=alt,history=history)


def analyze(lib,base,c):
    target=base[3]-1
    result={}
    for same in (True,False):
        low=threshold(lib,base,c,target,same,False)
        high=threshold(lib,base,c,target,same,True)
        a,b=low["best"],high["best"]
        if b:
            require(a and (a["delta_s"],a["trips"],a["total_wait_s"])<=
                    (b["delta_s"],b["trips"],b["total_wait_s"]),"bound inversion")
        result["slot" if same else "one"]=dict(optimistic=low,certified=high)
    return result
