"""Only request packing evidence on potentially improving paths.

All four service grades and both registration clocks share a physical
certificate index, never deadlines, queues or full-information action lists.
"""
from dataclasses import asdict
from time import monotonic_ns
from experiments.linyi_loading_check.checker import Result, check
from experiments.linyi_loading_check.integration import audit_result
from experiments.linyi_public_fifo.inputs import require
from . import crosscheck
from .frontier import Graph,Scenario,caps,inspect,MODES


def definitions(lib,bases,clock):
    graph=Graph(lib.case,clock,lib.necessary)
    plans={}
    for m in MODES:
        for key,(scans,days,sent,trips) in sorted(bases.items()):
            deadlines=caps(clock,scans,sent)[m]
            plans[key,m]=Scenario(graph,scans,days,clock,deadlines),deadlines
    return graph,plans


def outcomes(graph,plans,lib):
    marks=graph.physical(lib)
    scores={}
    for view,(model,_) in plans.items():
        lower=model.solve(marks)
        upper=model.solve(marks,"certified")
        require(lower and upper and lower.cost<=upper.cost and not upper.missing,"invalid dual bounds")
        scores[view]=(lower,upper)
    return marks,scores


def targets(scores,plans,marks,lib):
    """Names are used only to visit offline views in a deterministic round robin."""
    seen=set(lib.queries)
    orders=[]
    for ix,(view,(lo,hi)) in enumerate(scores.items()):
        if lo.cost==hi.cost:
            continue
        path=lo
        fallback=False
        if all(g in seen for g in path.missing):
            path=plans[view][0].solve(marks,"bypass")
            fallback=True
        if not path or path.cost>=hi.cost:
            continue
        requested=[g for g in path.missing if g not in seen]
        for j,g in enumerate(requested):
            orders.append((int(path.cost[0]==hi.cost[0]),j,ix,g,view,fallback))
    for _,_,_,g,view,alt in sorted(orders):
        if g not in seen:
            yield g,view,alt
            seen.add(g)


def route(case,scans,days,c,limits,plan,base,trips,proofs=None):
    departures=inspect(case,scans,days,c,limits,plan,proofs)
    delay=[d-b for d,b in zip(departures,base)]
    postponed=[i for i,d in enumerate(delay,1) if d>0]
    worst=max(delay,default=0)
    old_peak=max(b-s for s,b in zip(scans,base))
    new_peak=max(b-s for s,b in zip(scans,departures))
    return dict(trips=plan.cost[0],total_wait_s=plan.cost[1],saved_trips=trips-plan.cost[0],
                saved_ticket_s=-sum(delay),delay_peak_change_s=new_peak-old_peak,
                early=sum(d<0 for d in delay),same=sum(d==0 for d in delay),late_departures=len(postponed),
                delayed_at_least_4h=sum(d>=c["step"] for d in delay),
                later_slot=sum(d//c["step"]>b//c["step"] for d,b in zip(departures,base)),
                max_extra_wait_s=max(0,worst),worst_ticket=delay.index(worst)+1 if worst>0 else None,
                loads=[dict(slot=k,tickets=list(g)) for k,g in plan.loads],
                missing=[list(g) for g in plan.missing],dp_states=plan.nodes)


def run_file(lib,bases,c,budget,limit,can_query,save,history=None,previous_stop=None):
    """When history is supplied, only read its results. No new solver call."""
    graph,plans=definitions(lib,bases,c)
    initial=lib.catalogue()
    attempts=placed=negative=unresolved=0
    rows=[]
    reason=None
    previous={}
    while True:
        marks,scores=outcomes(graph,plans,lib)
        for view,(low,high) in scores.items():
            require(low.cost<=high.cost,"inverted interval")
            if view in previous:
                last_lo,last_hi=previous[view]
                require(last_lo<=low.cost<=high.cost<=last_hi,"nonmonotone refinement")
        previous={v:(lo.cost,hi.cost) for v,(lo,hi) in scores.items()}
        rows.append(dict(after_queries=attempts,objectives={k+"_"+m:[list(lo.cost),list(hi.cost)]
                                                           for (k,m),(lo,hi) in scores.items()}))
        if reason is not None:
            break
        if all(lo.cost==hi.cost for lo,hi in scores.values()):
            reason="CLOSED"
            break
        pending=list(targets(scores,plans,marks,lib))
        if not pending:
            reason="GAP_WITH_UNRESOLVED"
            break
        if attempts>=limit:
            reason="COUNT_LIMIT"
            break
        made=0
        for g,view,bypass in pending:
            if attempts>=limit:
                break
            if (history is None and not can_query()) or (history is not None and
                    previous_stop=="TIME_LIMIT" and attempts==len(history)):
                reason="TIME_LIMIT"
                break
            # Earlier additions in the round may already have resolved this group.
            if lib.classify(g)!=0 or g in lib.queries:
                continue
            request=dict(index=attempts,tickets=list(g),key=view[0],mode=view[1],bypass=bypass,
                         round=len(rows))
            if history is None:
                start=monotonic_ns()
                result=check([lib.jobs[i] for i in g],lib.case.kinds,lib.case.vehicle,budget)
                elapsed=monotonic_ns()-start
                result.contract()
                record=dict(**request,result=asdict(result),ns=elapsed)
                save(record)
            else:
                require(attempts<len(history),"missing query")
                record=history[attempts]
                require(all(record[k]==v for k,v in request.items()),"request order or input mismatch")
            audit_result(lib.case,g,Result(**record["result"]),budget)
            lib.add(g,record["result"],["new",attempts])
            attempts+=1
            made+=1
            status=record["result"]["verdict"]
            placed+=status=="PLACED"
            negative+=status=="INFEASIBLE"
            unresolved+=status=="UNRESOLVED"
        if reason is None:
            require(made>0,"no refinement")
    if history is not None:
        require(len(history)==attempts and previous_stop==reason,"budget replay")
    objects={}
    proofs={}
    for (k,mode),(lo,hi) in scores.items():
        scans,days,ref,ntrips=bases[k]
        deadlines=plans[k,mode][1]
        for _,g in hi.loads:
            if g not in proofs:
                proofs[g]=lib.proof(g)
        low=route(lib.case,scans,days,c,deadlines,lo,ref,ntrips)
        high=route(lib.case,scans,days,c,deadlines,hi,ref,ntrips,proofs)
        require(hi.cost<=(ntrips,sum(ref)-sum(scans)),"lost feasible baseline")
        if mode=="exact":
            require(high["max_extra_wait_s"]==0,"exact protection")
        if mode=="slot":
            require(high["later_slot"]==0,"slot protection")
        if mode=="one":
            require(high["max_extra_wait_s"]<=c["step"],"one-step protection")
        if mode!="due":
            require(high["delay_peak_change_s"]<=0,"peak deterioration")
        dual=crosscheck.solve(lib.case,scans,days,c,deadlines,lib.classify)
        require(dual==(lo.cost,hi.cost),"forward/backward disagreement")
        objects.setdefault(k,dict(reference=dict(trips=ntrips,total_wait_s=sum(ref)-sum(scans)),
                                   scenarios={}))["scenarios"][mode]=dict(lower=low,upper=high,
                                   trips_proved=hi.cost[0]==lo.cost[0],both_proved=hi.cost==lo.cost)
    for k in bases:
        for i in (0,1):
            v=[scores[k,m][i].cost for m in MODES]
            require(v==sorted(v,reverse=True),"non-nested optima")
    return dict(queries=attempts,placed=placed,infeasible=negative,unresolved=unresolved,stop=reason,
                initial=initial,final=lib.catalogue(),nodes=len(graph.arcs),edges=len(graph.list),
                iterations=rows,results=objects,
                certified_layouts=[dict(tickets=list(g),**p) for g,p in sorted(proofs.items())])
