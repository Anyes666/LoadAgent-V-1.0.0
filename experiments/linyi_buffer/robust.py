"""Delay every unregistered ticket in one closed block, preserving the sequence."""
from itertools import combinations
from functools import lru_cache

from experiments.linyi_frontier.library import Library
from experiments.linyi_guarded.policy import area_passes
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_window_plan.engine import position,restore


def shifted(offer,c,lag):
    require(type(lag) is int and lag>=0,"one-sided bound")
    t=offer.start*c["step"]
    late=tuple(s+lag if s>t else s for s in offer.scans)
    require(list(late)==sorted(late),"order")
    return late


def safe(reference,latest,c):
    return all(latest[i-1]+c["ready"]<=t*c["step"] for t,g,_ in reference for i in g)


def optimum(offer,late,c,allowed,whole):
    """Maximize ticket-seconds saved, forcing a first departure and exact final equality."""
    first,end=offer.start,offer.end
    target=len(offer.reference)
    cap={i:x for _,g,x in offer.reference for i in g}
    require(safe(offer.reference,late,c) and target<=offer.case.count,"reference infeasible")
    fixed=c["response"]+c["gate"]+c["work"]
    step=c["step"]
    queue=tuple(range(1,len(late)+1))
    last=tuple(i for i in queue if i not in cap)
    def relax(f,key,path):
        if key not in f or path<f[key]:
            f[key]=path
    layer={(queue,0):(0,())}
    expanded=0
    for k in range(first,end+1):
        nxt={}
        for (pending,count),(cost,prior) in layer.items():
            expanded+=1
            if target-count>end-k+1:
                continue
            t=k*step
            required={i for i in pending if i in cap and cap[i]<(k+1)*step}
            if k>first and not required:
                relax(nxt,(pending,count),(cost,prior))
            if count>=target:
                continue
            ready=tuple(i for i in pending if late[i-1]+c["ready"]<=t)
            for size in range(max(1,len(required)),len(ready)+1):
                if k==first and whole and size!=len(ready):
                    continue
                for rest in combinations(ready[1:size+1],size-1):
                    group=(ready[0],*rest)
                    if not required.issubset(group) or any(i not in cap for i in group):
                        continue
                    finish=t+fixed+c["each"]*sum(offer.case.ledger[i][0] for i in group)
                    if any(finish>cap[i] for i in group) or not allowed(group):
                        continue
                    new=tuple(i for i in pending if i not in group)
                    gain=sum(cap[i]-finish for i in group)
                    relax(nxt,(new,count+1),(cost-gain,prior+((k,group),)))
        layer=nxt
    return layer.get((last,target)),expanded


def solve(offer,c,late,whole,worker,settings,guard):
    lib=Library(offer.case)
    @lru_cache(None)
    def area(g):
        return area_passes(tuple(lib.jobs[i] for i in g),offer.case.vehicle,offer.case.kinds)
    deny=set()
    yes={}
    r=dict(start=offer.start,end=offer.end,whole=whole,unknown=0,upper_s=None,saved_s=None,states=0,
           attempts=[],chosen=[],status=None)
    while True:
        route,n=optimum(offer,late,c,lambda g:g not in deny and area(g),whole)
        r["states"]+=n
        if route is None:
            r["status"]="OPEN" if deny else "IMPOSSIBLE"
            break
        cost,loads=route
        if r["upper_s"] is None:
            r["upper_s"]=-cost
        for _,g in loads:
            if g in yes:
                continue
            if len(r["attempts"])>=settings["per_offer"]:
                r["status"]="CAP"
                return r
            guard(True)
            check=position(lib,g,worker,settings)
            r["attempts"].append(check)
            if check["layout"] is None:
                r["unknown"]+=1
                deny.add(g)
                break
            yes[g]=len(r["attempts"])-1
        else:
            r.update(status="OPTIMAL" if r["upper_s"]==-cost else "FEASIBLE",saved_s=-cost,
                     chosen=[dict(slot=k,entry=yes[g]) for k,g in loads])
            break
    return r


def audit(offer,c,late,result):
    if not result["chosen"]:
        require(result["saved_s"] is None and result["status"] in ("CAP","OPEN","IMPOSSIBLE"),"missing path")
        return
    seq=list(range(1,len(late)+1))
    jobs=restore(result,seq,offer.case,c)
    protected={i:x for _,g,x in offer.reference for i in g}
    served={}
    require(offer.start in jobs and len(jobs)==len(offer.reference) and max(jobs)<=offer.end,"window")
    for k,row in sorted(jobs.items()):
        g=row["sent"]
        require(g==sorted(set(g)) and g[0]==seq[0] and set(g)<=set(seq[:len(g)+1]),"queue")
        if result["whole"] and k==offer.start:
            require(tuple(g)==offer.initial,"wrong kickoff")
        for i in g:
            require(late[i-1]+c["ready"]<=k*c["step"] and
                    row["exit"]<=protected[i]<=offer.scans[i-1]+c["due"],"late")
            served[i]=row["exit"]
            seq.remove(i)
    require(served.keys()==protected.keys() and sum(protected.values())-sum(served.values())==
            result["saved_s"]>0,"balance")
