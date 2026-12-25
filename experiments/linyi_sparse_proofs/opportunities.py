"""Conditional optimization along identical R prefixes under strict no-later limits."""
from copy import copy

from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_frontier.frontier import Graph,Scenario,inspect
from .selection import key


def force(lines,graph,state,k,group):
    """Fix one departure at a precise time. The previous prefix is already fixed."""
    options=[x for x in lines[state] if graph.list[x.group]==group and x.first<=k<=x.last]
    require(len(options)==1,"unexpected or ambiguous prefix")
    item=options[0]._replace(first=k,last=k)
    lines[state]=[item]
    return item.nxt


def evaluate(lib,graph,marks,calendar,at,base,c,mode,prefix,certificates):
    scans,days,ref,allowed=base
    p=calendar.solve(marks,mode)
    if p is None:
        return None
    verified=mode=="certified"
    require(p.cost[0]==allowed and p.loads[:len(prefix)]==tuple(prefix),"quota or prefix")
    evidence=None
    if verified:
        evidence={}
        for _,g in p.loads:
            if key(g) not in certificates:
                certificates[key(g)]=dict(tickets=list(g),**lib.proof(g))
            evidence[g]=certificates[key(g)]
    leaves=inspect(lib.case,scans,days,c,ref,p,evidence)
    require(all(x<=r for x,r in zip(leaves,ref)),"late")
    nxt=len(prefix)
    return dict(total_wait_s=p.cost[1],saved_ticket_s=sum(ref)-sum(leaves),
                current=list(p.loads[nxt][1]) if p.loads[nxt][0]==at else [],
                loads=[dict(slot=k,tickets=list(g)) for k,g in p.loads],
                missing=[list(g) for g in p.missing])


def value(p):
    return p["total_wait_s"] if p is not None else None


def bounds(pair):
    lo,hi=value(pair["optimistic"]),value(pair["certified"])
    require(hi is None or (lo is not None and lo<=hi),"bad bounds")
    return lo,hi


def comparison(variants):
    lo,hi=bounds(variants["free"])
    wait_lo,wait_hi=bounds(variants["hold"])
    send_lo,send_hi=bounds(variants["send"])
    require(hi is not None and wait_hi is not None and lo<=wait_lo and hi<=wait_hi and
            (send_lo is None or lo<=send_lo) and (send_hi is None or hi<=send_hi),"wrong nesting")
    if send_lo is None:
        call="NEEDS_TRIP_OR_DELAY"
    elif send_hi is not None and send_hi<wait_lo:
        call="ADVANCE_BETTER"
    elif wait_hi<send_lo:
        call="WAIT_BETTER"
    elif send_lo==send_hi==wait_lo==wait_hi:
        call="EQUAL"
    else:
        call="OPEN"
    return dict(baseline_loss_min=max(0,wait_lo-hi),baseline_loss_max=wait_hi-lo,
                value_exact=lo==hi and wait_lo==wait_hi,send_class=call,
                send_attains_optimum=send_hi==lo,send_best_known_s=send_hi,
                free_lower_s=lo,free_upper_s=hi,hold_lower_s=wait_lo,hold_upper_s=wait_hi)


def explain(lib,base,c,record,minimum,all_proofs):
    """Before the first change, every actual R departure is forced by its ticket caps.

    Missing even one R ticket would make it wait longer. Any additional ticket
    adds strictly positive work per box and delays the original tickets.
    Thus the only changes possible without any later departure occur on R waits.
    """
    scans,days,ref,allowed=base
    graph=Graph(lib.case,c,lib.necessary)
    graph.quota=allowed
    require(c["each"]>0 and all(r[0]>0 for r in lib.case.ledger.values()),"strict service precondition")
    marks=graph.physical(lib)
    scenario=Scenario(graph,scans,days,c,ref)
    state=graph.start
    prefix=[]
    offers=[]
    for k,row in enumerate(record["timeline"]):
        require(row["slot"]==k and row["status"] in {"WAIT","EMPTY","SEND"},"control action")
        if row["status"]=="EMPTY":
            require(row["ready"]==0,"unidentified ready cargo")
            continue
        if row["status"]=="SEND":
            group=tuple(row["sent"])
            state=force(scenario.lines,graph,state,k,group)
            prefix.append((k,group))
            continue
        proposed=tuple(row["first"])
        require(len(proposed)==row["ready"]>0 and state!=graph.finish and lib.classify(proposed)==1,
                "representative wait event")
        variants={}
        for name in ("free","hold","send"):
            view=copy(scenario)
            view.lines=dict(scenario.lines)
            if name=="send":
                force(view.lines,graph,state,k,proposed)
            else:
                at=k+int(name=="hold")
                view.lines[state]=[q._replace(first=max(at,q.first)) for q in scenario.lines[state] if q.last>=at]
            variants[name]={side:evaluate(lib,graph,marks,view,k,base,c,side,prefix,all_proofs)
                            for side in ("optimistic","certified")}
        for item in variants["send"].values():
            require(item is None or item["current"]==list(proposed),"incorrect fixed truck")
        require(not any(q["current"] for q in variants["hold"].values()),"hold did not wait")
        comp=comparison(variants)
        offers.append(dict(slot=k,ready=row["ready"],pending=row["pending"],first=list(proposed),
                           **comp,variants=variants))
        # The reference now chooses to wait. A later slot with this same queue
        # state must not silently undo the departure restriction.
        scenario.lines[state]=[q._replace(first=max(k+1,q.first)) for q in scenario.lines[state] if q.last>k]
    require(state==graph.finish and len(prefix)==allowed,"reference incomplete")
    original=sum(ref)-sum(scans)
    # If only one direction has a tight certificate, each interval still has
    # to contain the same conditional optimum as the corresponding neighbor.
    if offers:
        require(offers[0]["free_lower_s"]<=minimum<=offers[0]["free_upper_s"],"root mismatch")
        for previous,nxt in zip(offers,offers[1:]):
            require(previous["hold_lower_s"]<=nxt["free_upper_s"] and
                    previous["hold_upper_s"]>=nxt["free_lower_s"],"incompatible adjacent bounds")
        require(offers[-1]["hold_lower_s"]<=original<=offers[-1]["hold_upper_s"],"tail mismatch")
    require(sum(e["baseline_loss_min"] for e in offers)<=original-minimum<=
            sum(e["baseline_loss_max"] for e in offers),"wait-opportunity totals")
    return dict(benchmark_total_s=original,optimum_total_s=minimum,saved_s=original-minimum,waits=offers)
