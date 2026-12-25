"""Only replay adapters see past rows and raw data. All scoring is downstream of the screen."""
from dataclasses import asdict
from time import perf_counter_ns
from functools import lru_cache

from experiments.linyi_loading_check.checker import check
from experiments.linyi_public_fifo.inputs import require, read
from experiments.linyi_public_fifo.run import write
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_guarded.policy import area_passes
from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_frontier.frontier import Graph, Scenario, Path, inspect
from experiments.linyi_frontier.library import Library

from .examples import CLOCK
from .independent import audit
from .panel import old_file
from .screen import select, residual, manifest, choices_of_size, assess, ready, fixed


def alternative_file(folder, key, view, size, budget, guard, verify):
    selection=choices_of_size(view,size)
    require(len(selection)==len(set(selection)) and selection,"candidate coverage")
    candidates=[]
    for j,ids in enumerate(selection):
        path=folder/"queries"/f"{key}_{j}.json"
        group=manifest(view,ids)
        if not verify and not path.exists():
            guard(query=True)
            start=perf_counter_ns()
            answer=check(group,view.kinds,view.vehicle,budget)
            elapsed=perf_counter_ns()-start
            answer.contract()
            write(path,dict(ids=list(ids),evidence=asdict(answer),ns=elapsed))
        row=read(path)
        a=row["evidence"]
        require(tuple(row["ids"])==ids and a["verdict"] in ("PLACED","INFEASIBLE","UNRESOLVED")
                and 0<=a["nodes"]<=budget.max_nodes and row["ns"]>=0,"queried group")
        if a["verdict"]=="PLACED":
            residual(view,ids,a["layout"])
        else:
            require(a["layout"] is None,"no negative certificates as loads")
        candidates.append(row)
    candidates.append(dict(ids=[],evidence=dict(verdict="WAIT",layout=[]),ns=0))
    return candidates


def independent_partial(case,scans,clock,first,plan):
    """Check the partial optimum via an independent time-expanded queue graph."""
    jobs={i:Ticket(i,scans[i-1],d,*case.ledger[i]) for i,d in case.customers.items()}
    def test(g):
        return area_passes([jobs[i] for i in g],case.vehicle,case.kinds)
    graph=Graph(case,clock,test)
    deadlines=tuple(s+clock["due"] for s in scans)
    d=max(scans,default=0)//86400+1
    lines=Scenario(graph,scans,d,clock,deadlines).lines

    @lru_cache(None)
    def best(key,free,cars):
        if not cars:
            return 0
        n=0
        for edge in lines.get(key,()):
            slot=max(free,edge.first)
            if slot<=edge.last:
                n=max(n,edge.size+best(edge.nxt,slot+1,cars-1))
        return n

    optimum=best(graph.start,first,case.count)
    best.cache_clear()
    pending=list(range(1,len(scans)+1))
    require(len(plan)<=case.count,"partial quota")
    for t,g in plan:
        require(t>=first and g and g==sorted(set(g)) and g[0]==pending[0] and
                set(g)<=set(pending[:len(g)+1]) and test(g),"partial prefix")
        exit_time=t*clock["step"]+fixed(clock)+sum(jobs[i].boxes for i in g)*clock["each"]
        for i in g:
            require(scans[i-1]+clock["ready"]<=t*clock["step"] and exit_time<=deadlines[i-1],"partial deadline")
            pending.remove(i)
        first=t+1
    require(len(scans)-len(pending)==optimum,"upper capacity")
    return optimum


def estimate(view,ids,layout):
    before=perf_counter_ns()
    z=assess(view,ids,layout)
    ns=perf_counter_ns()-before
    case,scans,order=residual(view,ids,layout)
    audit(case,scans,view.clock,view.slot+1,z)
    if z["state"]!="OPEN":
        inverse={i:j for j,i in enumerate(order,1)}
        plan=[(k,[inverse[i] for i in g]) for k,g in z["public_plan"]]
        n=independent_partial(case,scans,view.clock,view.slot+1,plan)
        require(n+z["lower_missing"]==len(scans),"partial count")
    else:
        require(z["lower_missing"]==0,"no deficit")
    z.pop("plan")
    return dict(visible=len(view.orders),eligible=len(ready(view)),**z),ns


def replay(folder,cfg,panel,budget,guard,verify=False):
    all_rows={}
    times=[]
    for key,(data,raw,_) in panel.items():
        target=cfg["focus"][key]
        cases=[]
        for t,r in enumerate(raw):
            if not r["sent"]:
                continue
            guard()
            view=select(*data[:2],CLOCK,t,raw[:t],0,exact_prefix=True)
            if t==target:
                probes=alternative_file(folder,key,view,len(r["sent"]),budget,guard,verify)
            else:
                probes=[dict(ids=r["sent"],evidence=dict(verdict="PLACED",layout=r["layout"]))]
            require(sum(x["ids"]==r["sent"] for x in probes)==1,"lost R")
            for index,row in enumerate(probes):
                ids=row["ids"]
                cert=row["evidence"]
                name="R" if ids==r["sent"] else ("WAIT" if not ids else "ALT"+str(index))
                item=dict(slot=t,focus=t==target,action=name,ids=ids,current=cert["verdict"],screens=[])
                cases.append(item)
                if cert["verdict"] not in ("PLACED","WAIT"):
                    require(name!="R","R not reproduced")
                    continue
                earlier=None
                for h in cfg["h"]:
                    guard()
                    seen=select(*data[:2],CLOCK,t,raw[:t],h,exact_prefix=True)
                    require(ready(seen)==ready(view),"new future job on first truck")
                    outcome,ns=estimate(seen,ids,cert["layout"])
                    if earlier is not None:
                        require(earlier["lower_missing"]<=outcome["lower_missing"],"prefix deficit decreased")
                        for term in ("pooled","volume","area"):
                            a,b=earlier[term],outcome[term]
                            require(b is None or (a is not None and b>=a),"non-prefix comparison")
                    earlier=outcome
                    item["screens"].append(dict(h=h,**outcome))
                    times.append(dict(key=key,slot=t,action=name,h=h,assessment_ns=ns))
        require(sum(x["action"]=="R" for x in cases)==9,"departures")
        all_rows[key]=cases
    return all_rows,times


def proof_bank(cfg,panel):
    """Only used after the entire masked table has been persisted."""
    case=next(iter(panel.values()))[0][0]
    lib=Library(case)
    for k,(data,_,queries) in panel.items():
        require(data[0]==case,"case mismatch")
        for j,q in enumerate(queries):
            lib.add(tuple(q["tickets"]),q["result"],[k,j])
    physical=old_file(cfg["old_trade"],"frontier.json")
    positive=old_file(cfg["old_tight"],"final.json")
    prefix=old_file(cfg["old_check"],"cross.json")["results"]
    for k in panel:
        groups=[(x["proof"]["geometry"],"frontier") for x in physical[k]["certified"]]
        groups.extend((x["proof"]["geometry"],"service") for x in positive[k].values())
        groups.append((prefix[k]["prefix"]["before"]["proof"],"predecessor"))
        for batch,label in groups:
            for slot,ids,proof in batch:
                g=tuple(ids)
                check_layout(case,g,proof["layout"])
                lib.positive.setdefault(lib.signature(g),(g,[k,label,slot],proof["layout"]))
    lib.index()
    return lib,prefix


def certify(case,scans,order,first,lib):
    """Find any wholly certified completion. No solver is asked for a new layout."""
    if not order:
        return []
    c=CLOCK
    adjusted=tuple(max(s,first*c["step"]-c["ready"]) for s in scans)
    limits=tuple(s+c["due"] for s in scans)
    graph=Graph(case,c,lambda g:lib.necessary(tuple(order[i-1] for i in g)))
    mapper={g:tuple(order[i-1] for i in g) for g in graph.list}
    scene=Scenario(graph,adjusted,adjusted[-1]//86400+1,c,limits)
    route=scene.solve([lib.classify(mapper[g]) for g in graph.list],"certified")
    if route is None:
        return None
    inspect(case,adjusted,adjusted[-1]//86400+1,c,limits,route)
    path=[]
    for slot,g in route.loads:
        ids=mapper[g]
        proof=lib.proof(ids)
        check_layout(lib.case,ids,proof["layout"])
        require(slot>=first,"past slot")
        path.append([slot,list(ids),proof["layout"]])
    return path


def hindsight(folder,cfg,panel,saved,guard):
    lib,old=proof_bank(cfg,panel)
    results={}
    for key,entries in saved.items():
        data,raw,_=panel[key]
        target=cfg["focus"][key]
        require(old[key]["prefix"]["slot"]==target,"prior focus")
        labels={}
        for row in entries:
            if not row["focus"] or not row["screens"]:
                continue
            guard()
            t=row["slot"]
            name=row["action"]
            ids=row["ids"]
            if ids:
                fileid=next(i for i,g in enumerate(choices_of_size(
                    select(*data[:2],CLOCK,t,raw[:t],0,exact_prefix=True),len(ids))) if tuple(ids)==g)
                coords=read(folder/"queries"/f"{key}_{fileid}.json")["evidence"]["layout"]
            else:
                coords=[]
            view=select(*data[:2],CLOCK,t,raw[:t],data[2]*86400//CLOCK["step"]+1,exact_prefix=True)
            result,_=estimate(view,ids,coords)
            remainder,times,order=residual(view,ids,coords)
            require(len(order)+len(ids)+sum(len(r["sent"]) for r in raw[:t])==60,"missing public tickets")
            assigned=None
            if result["state"]=="OPEN":
                assigned=certify(remainder,times,order,t+1,lib)
                flag="CERTIFIED" if assigned is not None else "UNRESOLVED"
                require(all(x["state"]=="OPEN" for x in row["screens"]),"false exclusion")
            else:
                flag="EXCLUDED"
            require(row["screens"][-1]["lower_missing"]<=result["lower_missing"],"nonmonotone offline")
            labels[name]=dict(status=flag,full=result,proof=assigned)
            if name=="R":
                then=old[key]["prefix"]
                require(result["area"]==then["after"]["need"] and result["quota"]==then["after"]["remaining"],
                        "original all-data result")
                for x in row["screens"]:
                    y=then["visible"][str(4*x["h"])]
                    require(x["area"]==y["need"] and x["known_left"]==y["known"] and
                            (x["state"]!="OPEN")==y["unsalvageable"],"prior assessment")
        witness=old[key]["prefix"]["before"]["proof"]
        expected=next((ids for slot,ids,_ in witness if slot==target),[])
        action=next(x["action"] for x in entries if x["focus"] and x["ids"]==expected)
        require(labels[action]["status"]=="CERTIFIED" and labels["R"]["status"]=="EXCLUDED","witness recovery")
        results[key]=labels
    return results
