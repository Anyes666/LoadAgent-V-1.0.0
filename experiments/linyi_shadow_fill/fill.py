"""Load the tickets due on the current shadow truck, then consider earlier service.

Every input to decide() is available by the current slot. A partial history
does not contain the actual future, a selected file name, or a clock label.
"""
from dataclasses import asdict
from math import prod
from time import perf_counter_ns

from experiments.linyi_guarded.policy import states
from experiments.linyi_signal.policy import leave,case_of
from experiments.linyi_joint_check.policy import choices,ids
from experiments.linyi_loading_check.checker import check
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_public_fifo.verify import check_layout


def subset(layout,group):
    """The single allowed upper box may descend when its base is not on board."""
    selected=set(group)
    rows=[list(p) for p in layout if p[0] in selected]
    support={(p[3],p[4]) for p in rows if p[5]==0}
    for p in rows:
        if p[5] and (p[3],p[4]) not in support:
            p[5]=0
    return rows


def candidates(st,mode,truck,c,shadow,owed):
    eligible=tuple(j for j in st.queue if j.scan+c["ready"]<=st.time)
    due=set(owed)
    ranked=[]
    for g in choices(eligible):
        keys=tuple(ids(g))
        covered=len(due.intersection(keys))
        if not covered:
            continue
        boxes=sum(j.boxes for j in g)
        end=leave(g,st.time,st.dock,c)
        if (end>g[0].scan+c["due"] or sum(j.mass100 for j in g)>truck.payload100 or
                sum(j.volume for j in g)>prod(truck[:3])):
            continue
        safe=covered==len(due) and end<=shadow["exit"]
        priority=(0,0,len(g) if mode=="P" else -len(g),boxes,keys) if safe else (
                  1,-covered,-len(g),boxes,keys)
        ranked.append((priority,g,keys,end,safe))
    return sorted(ranked,key=lambda r:r[0])


def decide(st,shadow,owed,mode,truck,kinds,c,budget,cap):
    require(mode in ("P","F") and type(cap) is int and 0<=cap<=128 and
            st.time==shadow["slot"]*c["step"] and owed==sorted(set(owed)) and
            set(owed).issubset(ids(st.queue)),"invalid recovery state")
    event=dict(slot=shadow["slot"],budget=st.budget,owed=owed,why=None,sent=[],exit=None,layout=[],
               queries=[],fallback=None,unknown=0)
    if not shadow["sent"]:
        event["why"]="IDLE"
        return event
    if not owed:
        event["why"]="PAID"
        return event
    if st.budget<=0:
        event["why"]="NO_TRUCK"
        return event
    support=set(shadow["sent"])
    for _,jobs,group,end,safe in candidates(st,mode,truck,c,shadow,owed):
        if support.issuperset(group):
            coords=subset(shadow["layout"],group)
        else:
            if len(event["queries"])>=cap:
                event["fallback"]="CAP"
                continue
            start=perf_counter_ns()
            result=check(jobs,kinds,truck,budget)
            ns=perf_counter_ns()-start
            result.contract()
            event["queries"].append(dict(tickets=list(group),result=asdict(result),ns=ns))
            event["unknown"]+=int(result.verdict=="UNRESOLVED")
            if result.verdict!="PLACED":
                continue
            coords=[list(p) for p in result.layout]
        check_layout(case_of(truck,kinds,jobs),group,coords)
        event.update(why="COVER" if safe else "RECOVER",sent=list(group),exit=end,layout=coords)
        return event
    event["why"]="BLOCKED"
    return event


def simulate(case,scans,days,c,mode,reference,once,budget,cap,guard=None):
    iterator=states(case,scans,days,c,reference)
    begun=False
    rows=[]
    due=set()
    prior=None
    while True:
        try:
            k,st,lead=iterator.send(prior)
        except StopIteration:
            break
        if guard:
            guard()
        shadow=reference[k]
        due.update(shadow["sent"])
        if not begun:
            prior=once[k]
            begun=prior["why"]=="ADVANCE"
            continue
        require(lead<=1,"more than one trip ahead")
        owed=sorted(due.intersection(ids(st.queue)))
        row=decide(st,shadow,owed,mode,case.vehicle,case.kinds,c,budget,cap)
        require(lead+int(bool(row["sent"]))-int(bool(shadow["sent"]))<=1,"lead bound")
        rows.append(row)
        prior=dict(row,action="SEND" if row["sent"] else "HOLD")
    require(begun,"one intervention required")
    return rows
