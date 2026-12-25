"""Direct forward search until equality of served sets AND truck counts.

Keys contain the actual ordered suffix. This does not use the compressed
state or earliest-departure recursion of LY-FRONTIER.
"""
from typing import NamedTuple

from experiments.linyi_frontier.frontier import slot_capacity,Path,inspect
from experiments.linyi_joint_check.policy import choices
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_sparse_proofs.selection import key as proof_key


class Score(NamedTuple):
    lost: int   # negative saving in ticket-seconds
    missing: int
    loads: tuple


class Schedule(NamedTuple):
    saved: int
    selected: tuple


def search(case,scans,c,ref,baseline,start,group,status,strict,whole):
    """At each time keep a single best path for every exact queue and trip count."""
    fixed=slot_capacity(c,case)
    step=c["step"]
    limit=len(baseline)
    left=tuple(range(1,len(scans)+1))
    before=sum(k<start for k in baseline)
    done={i for k,g in baseline.items() if k<start for i in g}
    left=tuple(i for i in left if i not in done)
    require(start not in baseline and start<max(baseline) and
            tuple(i for i in left if scans[i-1]+c["ready"]<=start*step)==group and group,
            "not a full ready WAIT")
    states={(left,before):Score(0,0,())}
    counts=before
    answers={}
    visited=0
    for k in range(start,max(baseline)+1):
        if not states:
            break
        regular=baseline.get(k,())
        counts+=bool(regular)
        left=tuple(i for i in left if i not in regular)
        target=(left,counts)
        t=k*step
        nxt={}
        def relax(key,score):
            if key not in nxt or score<nxt[key]:
                nxt[key]=score
        for (pending,used),label in states.items():
            visited+=1
            required={i for i in pending if ref[i-1]<(k+1)*step}
            if not required and k>start:
                relax((pending,used),label)
            if used==limit or not pending:
                continue
            ready=tuple(i for i in pending if scans[i-1]+c["ready"]<=t)
            for g in ((group,) if k==start and whole else choices(ready)):
                if not required.issubset(g):
                    continue
                end=t+fixed+c["each"]*sum(case.ledger[i][0] for i in g)
                if any(end>ref[i-1] for i in g):
                    continue
                mark=status(g)
                if mark!=1 and (strict or mark!=0):
                    continue
                rest=tuple(i for i in pending if i not in g)
                saving=sum(ref[i-1]-end for i in g)
                relax((rest,used+1),Score(label.lost-saving,label.missing+(mark!=1),label.loads+((k,g),)))
        # A returned path can always copy the reference suffix. Subsequent
        # deviations, if any, are separate non-overlapping segments.
        if target in nxt:
            s=nxt.pop(target)
            require(regular and k>start and s.lost<0 and counts-before==len(s.loads),"bad return")
            answers[k]=s
        states=nxt
    return answers,visited


def window(menu,horizon,local=False,begin=0):
    """Inclusive intervals. Global branch is weighted interval scheduling."""
    starts=sorted((k for k in menu if k>=begin),reverse=True)
    table={}
    for k in starts:
        def following(end):
            z=next((s for s in reversed(starts) if s>end),None)
            return table[z] if z is not None else Schedule(0,())
        best=following(k)
        options=[(-s.lost,end) for end,s in menu[k].items()
                 if horizon is None or end-k<=horizon]
        if local and options:
            gain,end=min(options,key=lambda z:(-z[0],z[1]))
            after=following(end)
            best=Schedule(gain+after.saved,((k,end),)+after.selected)
        elif not local:
            for gain,end in options:
                after=following(end)
                current=Schedule(gain+after.saved,((k,end),)+after.selected)
                if (-current.saved,len(current.selected),current.selected)<(-best.saved,len(best.selected),best.selected):
                    best=current
        table[k]=best
    return table[starts[-1]] if starts else Schedule(0,())


def full(base,menu,ids):
    """Compose segments and unchanged original loads deterministically."""
    out=list(base.items())
    prev=-1
    for k,end in ids:
        require(prev<k<=end,"overlapping parts")
        part=menu[k][end]
        out=[x for x in out if not k<=x[0]<=end]
        out.extend(part.loads)
        prev=end
    return tuple(sorted(out))


def audit(lib,base,c,reference,menu,policy,actual,certificates):
    scans,days,exits,count=base
    schedule=full(reference,menu,policy.selected)
    require(len(schedule)==count,"wrong number of trucks")
    code=Path((count,sum(exits)-sum(scans)-policy.saved),schedule,(),0)
    proofs=None
    if actual:
        proofs={}
        for _,g in schedule:
            name=proof_key(g)
            if name not in certificates:
                certificates[name]=dict(tickets=list(g),**lib.proof(g))
            proofs[g]=certificates[name]
    leaves=inspect(lib.case,scans,days,c,exits,code,proofs)
    require(sum(x-y for x,y in zip(exits,leaves,strict=True))==policy.saved,"saving mismatch")
    return sum(x<y for x,y in zip(leaves,exits,strict=True))


def assess(lib,base,c,reference,events,strict,whole,horizons,certificates):
    scans,_,exits,count=base
    require(len(reference)==count,"unknown control")
    menu={}
    expanded=0
    for row in events:
        k=row["slot"]
        menu[k],used=search(lib.case,scans,c,exits,reference,k,tuple(row["first"]),lib.classify,strict,whole)
        expanded+=used
        for end,item in menu[k].items():
            audit(lib,base,c,reference,menu,Schedule(-item.lost,((k,end),)),strict,certificates)
    choices_by_span=[]
    last=0
    for h in horizons:
        policy=window(menu,h)
        simple=window(menu,h,True)
        require(last<=policy.saved and simple.saved<=policy.saved,"nonmonotone global or impossible local")
        last=policy.saved
        def assess_plan(p):
            return dict(saved_s=p.saved,selected=[list(t) for t in p.selected],
                        earlier=audit(lib,base,c,reference,menu,p,strict,certificates))
        choices_by_span.append(dict(span=h,best=assess_plan(policy),local=assess_plan(simple)))
    return menu,dict(states=expanded,results=choices_by_span,options=[
        dict(start=k,end=e,saved_s=-s.lost,missing=s.missing,
             loads=[dict(slot=t,tickets=list(g)) for t,g in s.loads])
        for k,options in menu.items() for e,s in options.items()])


def combine(lib,base,c,control,decisions,horizons,certificates):
    reference={r["slot"]:tuple(r["sent"]) for r in control["timeline"] if r["sent"]}
    events=decisions["waits"]
    require([e["slot"] for e in events]==[r["slot"] for r in control["timeline"] if r["status"]=="WAIT"],
            "missing original opportunity")
    raw={}
    calls={}
    for tag,strict in [("possible",False),("verified",True)]:
        data={}
        raw[tag]=data
        menus={}
        for name in ("full","any"):
            menus[name],data[name]=assess(lib,base,c,reference,events,strict,name=="full",horizons,certificates)
        for a,b in zip(data["full"]["results"],data["any"]["results"],strict=True):
            require(a["best"]["saved_s"]<=b["best"]["saved_s"],"start freedom")
        require(data["any"]["results"][-1]["best"]["saved_s"]==decisions["saved_s"],"total optimum mismatch")
        for e in events:
            k=e["slot"]
            def earliest(z):
                return min((r-k for r in menus[z][k]),default=None)
            options=menus["full"][k]
            best=max((-s.lost+window(menus["any"],None,begin=r+1).saved for r,s in options.items()),default=None)
            original=e["variants"]["send"]["certified" if strict else "optimistic"]
            require((None if original is None else original["saved_ticket_s"])==best,"forced continuation mismatch")
            require(window(menus["any"],None,begin=k+1).saved==
                    decisions["benchmark_total_s"]-e["hold_lower_s"],"hold mismatch")
            require(window(menus["any"],None,begin=k).saved==
                    decisions["benchmark_total_s"]-e["free_lower_s"],"free mismatch")
            calls.setdefault(k,{})[tag]=dict(full=earliest("full"),any=earliest("any"),
                                             conditional_s=best)
    for stage in ("full","any"):
        for a,b in zip(raw["verified"][stage]["results"],raw["possible"][stage]["results"],strict=True):
            require(a["best"]["saved_s"]<=b["best"]["saved_s"],"witness above upper bound")
    for k,item in calls.items():
        for which in ("full","any"):
            lo,hi=item["possible"][which],item["verified"][which]
            require(hi is None or (lo is not None and lo<=hi),"return span inversion")
    decisions=[dict(slot=e["slot"],send_class=e["send_class"],loss_s=e["baseline_loss_min"],
                    **calls[e["slot"]]) for e in events]
    return dict(decisions=decisions,panels=raw,reference=[dict(slot=k,tickets=list(g)) for k,g in reference.items()])
