"""Given a truncated offer, optimize and independently place a single closed block.

No old geometry library, prior outcome labels, batch metadata, or unannounced
jobs can be passed to plan(). A timed reference is a hypothetical commitment.
"""
from functools import lru_cache
from typing import NamedTuple

from experiments.linyi_frontier.library import Library
from experiments.linyi_guarded.policy import area_passes
from experiments.linyi_public_fifo.inputs import Case,require
from experiments.linyi_public_fifo.fifo import try_load
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_tiling import certify,slicing
from experiments.linyi_rejoin.segments import search


class Offer(NamedTuple):
    case: Case
    scans: tuple
    initial: tuple
    reference: tuple
    end: int
    start: int


def cut(case,scans,shadow,k,h,c):
    """Outer causal mask. No full order counts or file keys in the returned Offer."""
    require(h>=0 and k>=0 and shadow[k]["action"]=="WAIT","bad starting offer")
    window=shadow[k:k+h+1]
    past={i for r in shadow[:k] for i in r["sent"]}
    clock=(k+h)*c["step"]
    ids=tuple(i for i,t in enumerate(scans,1) if t<=clock and i not in past)
    rank={i:j for j,i in enumerate(ids,1)}
    jobs={rank[i]:dict(case.customers[i]) for i in ids}
    counts={rank[i]:case.ledger[i] for i in ids}
    kinds={kind:case.kinds[kind] for kind in sorted({a for row in jobs.values() for a in row})}
    local=Case(case.vehicle,shadow[k]["budget"],kinds,jobs,counts)
    first=tuple(rank[i] for i in shadow[k]["certified"])
    compare=tuple((r["slot"],tuple(rank[i] for i in r["sent"]),r["exit"])
                  for r in window if r["sent"])
    return Offer(local,tuple(scans[i-1] for i in ids),first,compare,k+h,k),ids


def position(lib,g,worker,settings):
    jobs=[lib.jobs[i] for i in g]
    truck=lib.case.vehicle
    reason,_,layout=try_load(jobs,lib.case.kinds,truck)
    log=[dict(method="ORIGINAL",status=reason)]
    if layout is None:
        require(reason=="UNRESOLVED","screen failed")
        rects=certify.footprints(lib,g)
        for name,algorithm in [("corner",worker.solve),("slicing",slicing.solve)]:
            xy,stats=algorithm(rects,length=truck.length,width=truck.width,
                               limit=settings["nodes"],seed=settings["seed"])
            log.append(dict(method=name,status=stats["status"],nodes=stats["nodes"]))
            if xy is not None:
                layout=certify.restore(lib,g,rects,xy)
                break
    if layout is not None:
        check_layout(lib.case,g,layout)
    return dict(tickets=list(g),attempts=log,layout=layout)


def plan(offer,c,worker,settings,before_trial=None):
    case,scans,first,reference,end,k=offer
    require(len(scans)==len(case.ledger)==len(case.customers) and first and
            list(scans)==sorted(scans) and scans[-1]<=end*c["step"] and
            first==tuple(i for i,t in enumerate(scans,1) if t+c["ready"]<=k*c["step"]),
            "unavailable cargo")
    report=dict(start=k,horizon=end-k,chosen=[],attempts=[],states=0,unknown=0,cap=False,
                relaxed_best_s=0,saved_s=0,end=None)
    if not reference:
        return report
    original={}
    caps={}
    for t,g,finish in reference:
        require(k<t<=end and t not in original and not set(g).intersection(caps) and
                all(scans[i-1]+c["ready"]<=t*c["step"] and finish<=scans[i-1]+c["due"] for i in g)
                and finish==t*c["step"]+c["response"]+c["gate"]+c["work"]+
                            c["each"]*sum(case.ledger[i][0] for i in g),"invalid reference")
        original[t]=g
        caps.update({i:finish for i in g})
    require(len(original)<=case.count,"future quota")
    if not set(first)<=caps.keys():
        return report
    # The placeholder only preserves positions of still-queued non-target tickets.
    # No such ticket is allowed on a candidate load.
    deadlines=tuple(caps.get(i,(end+1)*c["step"]) for i in range(1,len(scans)+1))
    lib=Library(case)
    denied=set()
    verified={}
    @lru_cache(None)
    def eligible(g):
        return all(i in caps for i in g) and area_passes(
            tuple(lib.jobs[i] for i in g),case.vehicle,case.kinds)
    def status(g):
        return 1 if g not in denied and eligible(g) else -1
    while True:
        options,count=search(case,scans,c,deadlines,original,k,first,status,True,True)
        report["states"]+=count
        if not options:
            return report
        stop,score=min(options.items(),key=lambda x:(x[1].lost,x[0],x[1].loads))
        if not report["attempts"]:
            report["relaxed_best_s"]=-score.lost
        for _,g in score.loads:
            if g in verified:
                continue
            if len(report["attempts"])>=settings["per_offer"]:
                report["cap"]=True
                return report
            if before_trial is not None:
                before_trial()
            trial=position(lib,g,worker,settings)
            report["attempts"].append(trial)
            if trial["layout"] is None:
                report["unknown"]+=1
                denied.add(g)
                break
            verified[g]=len(report["attempts"])-1
        else:
            report.update(end=stop,saved_s=-score.lost,chosen=[
                dict(slot=t,entry=verified[g]) for t,g in score.loads])
            return report


def restore(plan,ids,case,c):
    """Translate local coordinates to externally audited public ticket numbers."""
    result={}
    for leg in plan["chosen"]:
        t=leg["slot"]
        entry=plan["attempts"][leg["entry"]]
        g=[ids[i-1] for i in entry["tickets"]]
        layout=[[ids[i-1],*row] for i,*row in entry["layout"]]
        check_layout(case,g,layout)
        finish=t*c["step"]+c["response"]+c["gate"]+c["work"]+c["each"]*len(layout)
        require(t not in result,"two concurrent trucks")
        result[t]=dict(slot=t,why="WINDOW",sent=g,exit=finish,layout=layout,unknown=0,fallback=None)
    return result
