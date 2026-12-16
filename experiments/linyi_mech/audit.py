"""Reconcile material, space, resource and time ledgers from emitted intervals."""
from collections import Counter, defaultdict
from experiments.linyi_v21.inputs import check
from experiments.linyi_v21.verify import verify_layout
from .flow import capacity


def reconcile(world,log,cfg,vehicles):
    orders={o["id"]:o for o in world["orders"]}
    units={u["id"]:u for u in world["units"]}
    trips={t["id"]:t for t in world["trucks"]}
    spec=cfg["unit"]
    check(not log["dispatch_authorized"] and not log["production_enabled"],"authority")
    check(len(orders)==len(world["orders"]) and len(units)==len(world["units"]),"unique")
    check(set(log["depart"])==set(trips),"trips")
    case=log["scenario"]
    cap=capacity(cfg["site"],case)
    cap["crossing"]=1
    limits=defaultdict(list)
    book=Counter()
    for k,i,w,a,b in log["intervals"]:
        check(a<b and 0<=i<cap[k],"resource bounds")
        limits[k,i].append((a,b))
        book[k,i,w,a,b]+=1
    for seq in limits.values():
        seq.sort()
        check(all(prev[1]<=nxt[0] for prev,nxt in zip(seq,seq[1:])),"resource overlap")
    events=defaultdict(list)
    pallet_changes=[]
    by_step=Counter()
    for e in log["events"]:
        w,a,b,op=e["w"],e["a"],e["b"],e["op"]
        check(e["ready"]<=a<b,"duration")
        events[w].append(e)
        kinds={k for k,i in e["resources"]}
        for k,i in e["resources"]:
            check(book[k,i,w,a,b]==1,"task reservation")
        expected={"dock":"person","load":"lift","secure":"person","refill":"lift","scan":"scan",
                  "wrap":"film","review":"review","move":"cart","build":"arm"}.get(op)
        if "bench" in kinds:
            check(op=="build" and case.get("separate_bench") and case["outage"][0]<=a<case["outage"][1],"bench")
            expected="bench"
        check(expected in kinds,"wrong machine")
        human=(not case["auto"] or op in case.get("manual_steps",()) or
               op in ("review","refill","dock","load","secure") or expected=="bench")
        check(("person" in kinds)==human,"operator")
        if op in ("scan","build","wrap"):
            s=cfg["seconds"][{"scan":"induct","build":"palletize","wrap":"wrap"}[op]]
            j=0 if human else 2
            check(b-a==s[j]+s[j+1]*units[w]["pieces"],"process time")
        elif op=="move":
            j=0 if human else 1
            check(e["drop"]-a==cfg["seconds"]["transfer"][j] and
                  b-e["drop"]==cfg["seconds"]["empty_return"][j],"move time")
        else:
            sec=cfg["seconds"]
            length={"load":sec["fork_load"],"dock":sec["dock_setup"],
                    "review":sec["exception"]+sec["rescan"],"refill":sec["empty_supply_s"],
                    "secure":sec["check_and_secure"]}
            check(b-a==length[op],"task time")
        if human:by_step[op]+=b-a
        if op=="build":
            pallet_changes.append((a,1,-1))
            if "outage" in case and "arm" in kinds:
                left,right=case["outage"]
                check(b<=left or a>=right,"offline")
        if op=="refill":
            pallet_changes.append((b,0,cfg["seconds"]["empty_supply_lot"]))
        if op=="move":
            check(len(e["cross"])==2,"return missing")
            for (l,r),(x,y) in zip(e["cross"],[(a,e["drop"]),(e["drop"],b)]):
                check(x<=l<r<=y and r-l==cfg["seconds"]["crossing"] and book["crossing",0,w,l,r]==1,"road")
    check(set(events)==set(units)|set(trips),"missing chain")
    stock=cfg["seconds"]["empty_supply_lot"]
    for _,_,change in sorted(pallet_changes):
        stock+=change
        check(0<=stock<=cfg["seconds"]["empty_supply_lot"],"empty supply")
    wait=Counter()
    wait_by=Counter()
    for w,op,a,b,reason in log["waits"]:
        check(b>a,"wait")
        wait_by[w,op]+=b-a
        wait[op,reason]+=b-a
    arrivals={}
    outside=Counter()
    start_delay=[]
    buffers=Counter((k,w,a,b) for k,i,w,a,b in log["intervals"] if k in ("inlet","mid","output"))
    for key,u in units.items():
        r=orders[u["order"]]
        check(u["trip"]==r["trip"] and r["stop"]==trips[u["trip"]]["stop"] and u["at"]==r["at"],"split or stop")
        a,b,h=spec["base_mm"]
        l,w,z=u["article_mm"]
        check(u["mm"]==[a,b,h+u["tiers"]*z] and u["mm"][2]<=spec["max_height_mm"]
              and u["pieces"]<=u["tiers"]*(a//l)*(b//w),"pallet envelope")
        check(u["weight_g"]==u["net_g"]+spec["pallet_g"]+spec["wrap_g"]<=spec["gross_g"],"pallet mass")
        seq=events[key]
        outside[r["at"]]+=1
        outside[seq[0]["a"]]-=1
        start_delay.append(seq[0]["a"]-r["at"])
        expected=["scan"]+(["review"] if u["issue"] else [])+([] if u["ready"] else ["build","wrap"])+["move"]
        check([e["op"] for e in seq if e["op"]!="refill"]==expected,"unit route")
        steps={e["op"]:e["a"] for e in seq}
        buffers["inlet",key,steps["scan"],steps.get("build",steps["move"])]-=1
        if not u["ready"]:
            buffers["mid",key,steps["build"],steps["wrap"]]-=1
            buffers["output",key,steps["wrap"],steps["move"]]-=1
        check(seq[0]["a"]>=r["at"] and all(a["b"]<=b["a"] for a,b in zip(seq,seq[1:])),"precedence")
        check(sum(t for (w,_),t in wait_by.items() if w==key)+sum(e["b"]-e["a"] for e in seq)==seq[-1]["b"]-r["at"],"unit wait")
        arrivals[key]=seq[-1]["drop"]
    check(not any(buffers.values()),"buffer occupancy")
    for oid,o in orders.items():
        parts=[u for u in units.values() if u["order"]==oid]
        check(parts and sum(x["pieces"]for x in parts)==o["pieces"] and sum(x["net_g"]for x in parts)==o["net_g"],"order balance")
    loaded=set()
    trips_out=[]
    for key,t in trips.items():
        seq=events[key]
        slots=[u for u in units.values() if u["trip"]==key]
        verify_layout([dict(u,pieces=1)for u in slots],t["layout"],vehicles[t["model"]])
        check(len(slots)<=cfg["site"]["slots_per_trip"],"staging")
        check([e["op"] for e in seq]==["dock"]+["load"]*len(slots)+["secure"],"trip route")
        check([e["unit"] for e in seq[1:-1]]==[q[0] for q in t["layout"]],"load sequence")
        check(all(e["bay"]==seq[0]["bay"] for e in seq),"bay change")
        check(all(a["b"]<=b["a"] for a,b in zip(seq,seq[1:])),"truck chronology")
        staged=max(arrivals[u["id"]] for u in slots)
        dock,depart=seq[0]["a"],seq[-1]["b"]
        check(max(staged,t["arrival"])<=dock and depart==log["depart"][key],"premature")
        check(t["call"]<=t["confirm"]<=t["arrival"],"offer")
        check(book["dock",seq[0]["bay"],key,dock,depart]==1,"dock released early")
        check(wait_by[key,"yard"]+wait_by[key,"dock"]==dock-t["arrival"],"truck wait")
        check(sum(n for (w,_),n in wait_by.items() if w==key)+sum(e["b"]-e["a"] for e in seq)==depart-t["arrival"],"trip time")
        loaded.update(e["unit"] for e in seq[1:-1])
        handoff=depart+t["travel"]+t["handling"]
        trips_out.append(dict(trip=key,staged=staged,dock=dock,depart=depart,wait=dock-t["arrival"],
                              handoff=handoff,late=max(0,handoff-t["due"]),due=t["due"]))
    check(loaded==set(units),"missing load")
    lanes={r["trip"]:r for r in trips_out}
    count_late=sum(lanes[o["trip"]]["late"]>0 for o in orders.values())
    hours=cfg["money"]["assumed_shift_hours"]
    stop=max(t["depart"]for t in trips_out)
    elapsed=stop-world["info"]["start"]
    wc=case["workers"]
    peak=waiting=0
    for _,change in sorted(outside.items()):
        waiting+=change
        check(waiting>=0,"pre-inspection queue")
        peak=max(waiting,peak)
    check(waiting==0,"unfinished intake")
    human_s=sum(by_step.values())
    check(human_s==sum(b-a for k,i,w,a,b in log["intervals"] if k=="person"),"labor")
    return dict(labor_s=human_s,labor_by_step=by_step,roster=wc,late_tickets=count_late,
                departure_48h_over=sum(lanes[o["trip"]]["depart"]-o["at"]>172800 for o in orders.values()),
                dwell_s=sum(lanes[o["trip"]]["depart"]-o["at"] for o in orders.values()),
                truck_wait_s=sum(t["wait"] for t in trips_out),end=stop,elapsed_s=elapsed,
                peak_before_inspection=peak,max_time_to_inspection_s=max(start_delay),
                min_slack_s=min(t["due"]-t["handoff"] for t in trips_out),
                jobs=len(log["events"]),handoffs=len(orders),manual_jobs=sum(any(k=="person" for k,i in e["resources"]) for e in log["events"]),
                last_handoff=max(t["handoff"]for t in trips_out),trip_log=trips_out,established_profit=None,
                wait_reasons={f"{k}/{r}":v for (k,r),v in sorted(wait.items())},shift_s=hours*3600,
                auto_arm_jobs=sum(e["op"]=="build" and ["arm"]==[k for k,i in e["resources"]] for e in log["events"]),
                diverted=sum(k=="bench" for k,i,w,a,b in log["intervals"]))
