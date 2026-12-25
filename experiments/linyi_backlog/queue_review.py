"""Post-hoc readout of head-of-line delays. No service settings are changed."""
from collections import Counter
from functools import lru_cache

from experiments.linyi_service import strip
from experiments.linyi_single_lane.source import check
from experiments.linyi_single_lane.replay import choice
from experiments.linyi_handling_units.model import HandlingReplay
from experiments.linyi_handling_units.verify import trip_layout
from .calendar import make_trip, paired, byday


ASSETS = [(0,0),(0,1),(1,0),(1,1)]


def cannot_short(q):
    a,b,_ = q["mm"]
    return len(q["columns"])>(12750//(a+50))*(2350//(b+50))


def trial(rows,s):
    engine = HandlingReplay(rows,s)
    todo = [q for q in rows if not q["blocks"]]
    free = dict.fromkeys(ASSETS,0)
    trips,passes = [],[]
    clock,dock = -14400,0
    while todo:
        clock += 14400
        check(clock<1000*86400,"calendar")
        ready = [q for q in todo if q["scan"]+1800<=clock]
        available = [v for v,t in free.items() if t<=clock]
        if not ready or not available:
            continue
        skip = int(all(k==0 for k,_ in available) and cannot_short(ready[0]))
        n,m,j = choice([(engine.prefix(ready[skip:],model),model,i) for model,i in available])
        if not n:
            continue
        ids = [q["i"] for q in ready[skip:skip+n]]
        xy = engine.test(tuple(ids),m)[0]
        t = make_trip(rows,s,(m,j),ids,xy,clock,dock,1800)
        if skip:
            passes.append(dict(trip=len(trips)+1,protected=ready[0]["i"]))
        free[m,j],dock = t["free"],t["exit"]
        todo = [q for q in todo if q["i"] not in ids]
        trips.append(t)
    return dict(trips=trips,passes=passes,unresolved=sorted(engine.why),delay=1800,step=14400,extra=0,policy="pass1")


def waiting(rows, ts, ledger, masks):
    """Count everyone waiting behind the front bill. Half-open intervals avoid time double-counting."""
    valid = sorted(masks)
    points = sorted({rows[i]["scan"]+1800 for i in valid}|{t[k] for t in ts for k in ("call","free")})
    exposures,clock,breakdown = Counter(),Counter(),Counter()
    for a,b in zip(points,points[1:]):
        queue=[i for i in valid if rows[i]["scan"]+1800<=a<ledger[i]["call"]]
        if not queue:
            continue
        occupied={tuple(t["vehicle"]) for t in ts if t["call"]<=a<t["free"]}
        free=set(ASSETS)-occupied
        allowed={v[0] for v in free}
        status="busy" if not free else "open" if allowed&masks[queue[0]] else "blocked_front"
        exposures[status]+=(b-a)*len(queue)
        clock[status]+=b-a
        if status=="blocked_front":
            breakdown[queue[0]]+=(b-a)*len(queue)
    check(sum(exposures.values())==sum(r.get("wait",0) for r in ledger), "exposure identity")
    return dict(ticket_seconds=dict(exposures),clock_seconds=dict(clock),heads=len(breakdown)),breakdown


def audit_slots(rows,trips,ledger,step,masks):
    """Replay unused time slots retrospectively. Later calls are never inputs to the trial."""
    booked = {t["call"] for t in trips}
    details=[]
    for t in range(0,trips[-1]["call"],step):
        if t in booked:
            continue
        free = set(ASSETS)-{tuple(z["vehicle"]) for z in trips if z["call"]<=t<z["free"]}
        if not free:
            continue
        queue = sorted(i for i in masks if rows[i]["scan"]+1800<=t<ledger[i]["call"])
        if not queue:
            continue
        check({m for m,_ in free}=={0} and masks[queue[0]]=={1}, "idle front")
        next_use = [min((z["call"] for z in trips if z["call"]>t and tuple(z["vehicle"])==v),default=None)
                    for v in free]
        would_conflict = all(n is not None and n-t<=172800 for n in next_use)
        smaller = [i for i in queue if 0 in masks[i]]
        in_time = [i for i in smaller if t+2260+30*rows[i]["pieces"]<=rows[i]["scan"]+172800]
        details.append(dict(at=t,first=queue[0],queue=len(queue),can_carry=len(smaller),
                            might_be_timely=len(in_time),next_use=next_use,would_conflict=would_conflict))
    return dict(idle=len(details),short_can_take=sum(z["can_carry"]>0 for z in details),
                no_timely=sum(z["might_be_timely"]==0 for z in details),
                conflicts=sum(z["would_conflict"] for z in details)),details


def calculator(rows,s):
    """Independent prefix, clock and fee accounting. Use the same verified shelf geometry."""
    @lru_cache(maxsize=4096)
    def fit(ids,m):
        cargo = [c for i in ids for c in rows[i]["columns"]]
        v=s["fleet"][-2+m]
        result=strip.pack(cargo,v)
        if not result:
            return -1
        xy=strip.center_block(cargo,v,result["placements"])
        return int(strip.projected(cargo,v,xy)["centered"])

    def prefix(ids,m):
        best=0
        for n in range(1,len(ids)+1):
            ok=fit(tuple(ids[:n]),m)
            if ok<0:
                break
            if ok:
                best=n
        return best

    active = [q["i"] for q in rows if not q["blocks"]]
    masks = {i:{m for m in (0,1) if fit((i,),m)==1} for i in active}
    check(all(masks.values()),"solo")
    def check_trace(rec, original=None):
        step,extra=rec["step"],rec["extra"]
        check(rec["unresolved"]==[q["i"] for q in rows if q["blocks"]] and rec["delay"]==1800,
              "unresolved identity")
        todo = list(active)
        ledger=[dict(i=i,status="held") for i in range(len(rows))]
        end,prev = 0,-step
        free = dict.fromkeys(ASSETS,0)
        bill,moves = Counter(),0
        skips=[]
        for z,t in enumerate(rec["trips"]):
            call,token,ids=t["call"],tuple(t["vehicle"]),t["ids"]
            check(call%step==0 and call>=prev+step and token in free and free[token]<=call,"same vehicle / grid")
            if original is not None:
                anchor=original[z]
                check(all(t[k]==anchor[k] for k in ("ids","positions","vehicle")),"fixed manifest")
                minimum=max(prev+step,free[token],max(rows[i]["scan"]+1800 for i in ids))
                check(call-step<minimum<=call,"earliest reserved time")
            else:
                for a in range(prev+step,call+1,step):
                    visible=[i for i in todo if rows[i]["scan"]+1800<=a]
                    available=[v for v in ASSETS if free[v]<=a]
                    if not available or not visible:
                        check(a<call,"empty or unavailable")
                        continue
                    pass_one=(rec["policy"]=="pass1" and masks[visible[0]]=={1} and
                              all(k==0 for k,_ in available) and cannot_short(rows[visible[0]]))
                    line=visible[int(pass_one):]
                    best,m,j=min((-prefix(line,k),k,x) for k,x in available)
                    n=-best
                    if a<call:
                        check(n==0,"missed feasible wave")
                        continue
                    chosen=line[:n]
                    check(n>0 and token==(m,j),"choice")
                    if pass_one:
                        skips.append(dict(trip=z+1,protected=visible[0]))
                    for i in line[n+1:n+1+extra]:
                        if fit(tuple(chosen+[i]),m)==1:
                            chosen.append(i)
                    check(ids==chosen,"wrong loaded list")
            lifts=trip_layout(rows,t)
            if "lifts" in t:
                check(t["lifts"]==lifts,"physical layout drift")
            else:
                t["lifts"]=lifts
            moves+=len(lifts)
            check(len(lifts)==sum(rows[i]["pieces"] for i in ids),"handling count")
            dock=max(call+1845,end)
            end=dock+415+30*len(lifts)
            free[token]=end+172800
            check([t[k] for k in ("arrival","dock","exit","free")]==[call+1800,dock,end,free[token]],"work")
            expected=dict(transport=(730000,823048)[token[0]],vehicle_wait=-(-5*(dock-call-1800)//3),
                          freight_wait=sum(-(-(call-rows[i]["scan"]-1800)//18) for i in ids),work=end-dock+90)
            check(expected==t["cost"],"fee")
            bill.update(expected)
            for i in ids:
                ready=rows[i]["scan"]+1800
                check(ready<=call and i in todo,"once and ready")
                todo.remove(i)
                age=end-rows[i]["scan"]
                ledger[i]=dict(i=i,status="timely" if age<=172800 else "late",trip=z+1,call=call,
                               exit=end,age=age,wait=call-ready)
            prev=call
        check(not todo and skips==rec.get("passes",[]),"open or undocumented bypass")
        count=Counter(r["status"] for r in ledger)
        score=dict(timely=count["timely"],late=count["late"],held=count["held"],wait_s=sum(x.get("wait",0) for x in ledger),
                   trips=len(rec["trips"]),lifts=moves,last_exit=end,charges=dict(bill),total_fen=sum(bill.values()),
                   long=sum(t["vehicle"][0] for t in rec["trips"]))
        return score,ledger
    return check_trace,masks


def history_partition(rows,groups):
    # Upper limits on how much floor the previous class-specific assumptions could ever remove.
    check(len(groups)==23,"history")
    details=[]
    for g in groups:
        all_seen=[rows[k] for k in g["ids"]]
        cargo=[r for r in all_seen if not r["blocks"]]
        other=[r for r in cargo if not (r["panel"] or r["can_stack"])]
        measure=lambda items:sum(r["mm"][0]*r["mm"][1]*len(r["columns"]) for r in items)
        floor=measure(other)
        details.append(dict(batch=g["no"],active=len(cargo),ordinary=len(other),other_floor=floor,
                            other_above_175=floor>42875000,other_above_remark=floor>2450*g["length"],
                            all_plain=measure(cargo),seen_cube=sum(q["declared"] for q in all_seen),
                            partial_under=sum(q["declared"] for q in all_seen)<=2450*3000*g["length"]))
    return {k:sum(t[k] for t in details) for k in details[0] if k!="batch"},details
