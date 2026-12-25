"""Verify the relaxed models separately and decompose one optimal path."""
from collections import Counter,defaultdict
from functools import lru_cache
from math import prod

from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_frontier.frontier import Graph,Scenario,inspect,Path,caps,MODES
from experiments.linyi_frontier.evidence import rebuild_baseline
from . import relaxed

LEVELS=("volume","area","flat")


def oracle(case,clock):
    """Assemble shared shape-free constraints via independent sums."""
    L,W,H,M=case.vehicle
    types=case.kinds
    valid={k:min(x[:2])<=min(L,W) and max(x[:2])<=max(L,W) and x.height<=H for k,x in types.items()}
    supports={k:2 if 2*t.height<=H and t.bearing7*prod(t[:2])>=t.mass100*100000 else 1
              for k,t in types.items()}

    @lru_cache(maxsize=None)
    def grade(group):
        # 0 even the mass/cube test fails, 1 volume, 2 volume & layered area,
        # 3 all three relaxations. The order is local to these lower bounds.
        if (sum(case.ledger[i][1] for i in group)>M or
                sum(case.ledger[i][2] for i in group)>L*W*H):
            return 0
        counts=Counter()
        for i in group:
            counts.update(case.customers[i])
        if not all(valid[k] for k in counts):
            return 1
        if sum(n*prod(types[k][:2]) for k,n in counts.items())<=L*W:
            return 3
        area=sum(((n+supports[k]-1)//supports[k])*prod(types[k][:2]) for k,n in counts.items())
        return 2 if area<=L*W else 1

    graph=Graph(case,clock,lambda g:grade(g)>0)
    marks={name:[int(grade(g)>=num) for g in graph.list] for num,name in enumerate(LEVELS,1)}
    return graph,marks,grade


def objective(row):
    return (row["trips"],row["total_wait_s"]) if row else None


def path(row):
    return Path(objective(row),tuple((x["slot"],tuple(x["tickets"])) for x in row["loads"]),(),0)


def plans(model,case,scans,days,c,limits,graph,marks,grade):
    check=Scenario(graph,scans,days,c,limits)
    result={}
    for i,mode in enumerate(LEVELS,1):
        r=model.solve(scans,days,limits,mode)
        p=check.solve(marks[mode],mode="certified")
        require(objective(r)==(p.cost if p else None),"inconsistent relaxation "+mode)
        if r:
            candidate=path(r)
            inspect(case,scans,days,c,limits,candidate)
            require(all(grade(g)>=i for _,g in candidate.loads),"relaxation violation")
            r=dict(r,area_violations=sum(grade(g)<2 for _,g in candidate.loads),
                   flat_violations=sum(grade(g)<3 for _,g in candidate.loads))
        result[mode]=r
    for a,b in zip(LEVELS,LEVELS[1:]):
        require(not result[b] or (result[a] and objective(result[a])<=objective(result[b])),"not nested")
    return result


def divergence(case,scans,days,c,base,exact,timeline,evidence):
    p=path(exact)
    inspect(case,scans,days,c,base,p,evidence)
    proposed={k:list(g) for k,g in p.loads}
    reference={e["slot"]:e["sent"] for e in timeline if e["sent"]}
    changes=[e for e in timeline if e["sent"]!=proposed.get(e["slot"],[])]
    first=None
    if changes:
        e=changes[0]
        k=e["slot"]
        require(e["status"]=="WAIT" and not e["sent"] and proposed[k],"first divergence not an advance")
        first=dict(slot=k,ready=e["ready"],pending=e["pending"],selected=proposed[k],
                   original_first=e["first"],all_ready=e["ready"]==len(proposed[k]))
    def positions(plan):
        return {i:(k,sum(case.ledger[j][0] for j in g)) for k,g in plan.items() for i in g}
    old,new=map(positions,[reference,proposed])
    require(set(new)==set(old)==set(range(1,len(scans)+1)),"ticket mismatch")
    delta=[]
    for i in sorted(new):
        ds=old[i][0]-new[i][0]
        db=old[i][1]-new[i][1]
        saved=c["step"]*ds+c["each"]*db
        require(saved>=0,"later than protected baseline")
        delta.append(dict(ticket=i,slots_earlier=ds,fewer_boxes=db,saved_s=saved))
    require(sum(x["saved_s"] for x in delta)==exact["saved_ticket_s"],"time accounting")
    return dict(first=first,changes=len(changes),tickets=delta)


def study_file(src,f,confirmed):
    cfg,items,c,_,ledger,*_=src
    case=items[f+"A"][0]
    model=relaxed.prepare(case,c)
    graph,marks,grade=oracle(case,c)
    out={}
    for suffix in ("A","B"):
        key=f+suffix
        case0,scans,days=items[key]
        require(case==case0,"different freight between clocks")
        ref=ledger[key]["methods"]["R"]
        exits=rebuild_baseline(case,scans,c,ref)
        conditions={"due":tuple(t+c["due"] for t in scans)}
        changed=None
        physical={}
        if ref["full"]:
            conditions=caps(c,scans,exits)
            result=confirmed["results"][key]
            evidence={tuple(x["tickets"]):x for x in confirmed["certified_layouts"]}
            for mode in MODES:
                data=result["scenarios"][mode]
                require(data["both_proved"] and objective(data["upper"])==objective(data["lower"]),
                        "unproved physical objective")
                r=data["upper"]
                inspect(case,scans,days,c,conditions[mode],path(r),evidence)
                physical[mode]=r
            changed=divergence(case,scans,days,c,exits,physical["exact"],ref["timeline"],evidence)
        else:
            require(confirmed is None,"unpaired original")
        modes={}
        for mode,limits in conditions.items():
            row=plans(model,case,scans,days,c,limits,graph,marks,grade)
            tested=physical.get(mode)
            if tested:
                require(row["area"] and objective(row["area"])<=objective(tested),"unsafe physical relaxation")
            row["physical"]=None if not tested else {p:tested[p] for p in ("trips","total_wait_s")}
            modes[mode]=row
        out[key]=dict(full=ref["full"],quota=case.count,baseline_trips=ref["trips"],modes=modes,changes=changed)
    grade.cache_clear()
    return out
