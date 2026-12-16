"""Verify the native trace before building any UI. All quantities here use integer base units."""
from collections import Counter, defaultdict
from math import ceil, prod
from statistics import median
from . import capacity, decisions, economics, loading
from .archive import check, canonical

DAY=86400
LIMIT=2*DAY


def distribution(xs):
    ys=sorted(xs)
    n=len(ys)
    return dict(n=n,median=median(ys),p95=ys[ceil(n*.95)-1],max=ys[-1],total=sum(ys)) if n else dict(n=0)


def snapshot(payload, result, t):
    """[0,t). Outstanding includes goods outside, unscanned, assigned and residual orders."""
    counts=Counter(dict(arrived=0, started=0, scanned=0, ready=0, departed=0, handed=0,
                        departed_on_time=0, overdue_open=0, incomplete_48h_from_arrival=0))
    for (at,_),r in zip(payload["stream"],result["tickets"],strict=True):
        if at>=t:
            break
        counts["arrived"]+=1
        counts["started"]+=r[0]<t
        counts["scanned"]+=r[1]<t
        counts["ready"]+=0<=r[6]<t
        if r[8]<t:
            if r[7]<0:
                counts["handed"]+=1
            else:
                counts["departed"]+=1
                counts["departed_on_time"]+=r[8]<=r[1]+LIMIT
        else:
            counts["overdue_open"]+=r[1]+LIMIT<t
            counts["incomplete_48h_from_arrival"]+=at+LIMIT<t
    counts["outside"]=counts["arrived"]-counts["started"]
    counts["outstanding"]=counts["arrived"]-counts["departed"]-counts["handed"]
    counts["inside"]=counts["outstanding"]-counts["outside"]
    counts["ready_not_out"]=counts["ready"]-counts["departed"]
    counts["called"]=sum(v["call"]<t for v in result["trips"])
    counts["trips_out"]=sum(v["end"]<t for v in result["trips"])
    return dict(counts)


def prefix(result,t):
    # Exclude future completions even if the full path is now available.
    tickets=[]
    for i,row in enumerate(result["tickets"]):
        if row[0]<t:
            tickets.append([i]+[v if v<t else -1 for v in (row[0],row[1],row[2],row[3],row[4],
                            row[6],row[8])]+[row[5] if 0<=row[4]<t else 0])
    trips=[{k:v if k not in ("arrive","gate","dock","end") or v<t else -1 for k,v in r.items()}
           for r in result["trips"] if r["call"]<t]
    return canonical([tickets,trips])


def magazine(payload,rows):
    seq=sorted((r[4],i,r[5]) for i,r in enumerate(rows) if r[4]>=0)
    n=0
    for t,i,extra in seq:
        count=payload["templates"][payload["stream"][i][1]]["stock"].get("PALLET",0)
        check(extra==14*sum(j>0 and j%8==0 for j in range(n,n+count)), "magazine clock")
        n+=count
    return n


def verify_geometry(v, fleet, members):
    f=fleet[v["token"]]
    plan=loading.plan(members,f)
    check(plan is not None and plan["count"]==len(members) and plan["projection"]["centered"]
          and len({b["stop"] for b in members})==1 and all(b["send"] and not b["hard"] for b in members)
          and v["arrive"]==v["call"]+f["response_s"],"vehicle or release screen")
    for key,expected in [("mass","mass_g"),("cube","volume_mm3"),("area","area_mm2"),
                         ("cycles","cycles"),("load","load_s")]:
        check(v[key]==plan[expected], "independent geometry mismatch "+key)
    # Translate the plate/fixture cycles into a time interval for each order, including empty returns.
    t=v["dock"]+45+90
    spans={}
    for unit in plan["placements"]:
        k=unit["order_id"]
        start=t
        for s in unit["steps"]:
            s["start_s"]=t
            t+=s["position_s"]+s["present_s"]+s["load_return_s"]
            s["end_s"]=t
        check(t-start==unit["load_s"],"unit load duration")
        spans.setdefault(k,[start,t])[1]=t
    check(t+240+40==v["end"] and len(spans)==len(members),"last unit to gate")
    return f,plan,spans


def run_arm(data,bills,orders,roads,tail,arm,result,clock):
    cut=data["horizon"]
    rows=result["tickets"]
    native_trips=result["trips"]
    ages=defaultdict(list)
    obs=capacity.audit(data,result)
    triggers=decisions.verify(data,arm,result)
    check(magazine(data,rows)==result["pallets"],"pallet flow")
    check(result["last"]==clock[-1] and len(clock)==len(set(clock)) and clock[0]==0, "native clock")
    ticks=set(clock)
    fleet=[f for f in data["fleet"] for _ in range(f["quantity"])]
    lines=[]
    for i,(s,r) in enumerate(zip(orders,rows,strict=True)):
        at,ref=data["stream"][i]
        b=bills[ref]
        check((s["arrival_s"],s["base"])==(at,b["id"]) and
              all(x in ticks for x in (at,r[0],r[1],r[2],r[3],r[4],r[6],r[8]) if x>=0),"ticket clock")
        start,scan,exam,transfer,build,extra,ready,ix,end=r
        call=native_trips[ix]["call"] if ix>=0 else None
        line=dict(id=s["id"],base=b["id"],day=s["day"],stop=b["stop"],path=b["path"],
                  intake_people_s=b["intake_people_s"],prep_people_s=b["prep_people_s"],
                  units=b["units"],netFreightFen=b["netFreightFen"],freightFen=b["freightFen"],
                  arrival_s=at,start_s=start,scan_s=scan,deadline_s=scan+LIMIT,
                  assess_s=None if exam<0 else exam,transfer_s=transfer,prepare_s=None if build<0 else build,
                  magazine_s=extra,ready_s=None if ready<0 else ready,call_s=call,
                  wait_s=None if ix<0 else call-ready,trip=None if ix<0 else ix,
                  exit_s=None if ix<0 else end,handed_s=end if ix<0 else None,
                  measured_scan_s=None,actual_arrival_s=None,actual_profit_fen=None)
        ages["outside"].append(start-at)
        ages["beforeScan"].append(scan-at)
        if ix>=0:
            ages["afterScan"].append(end-scan)
            ages["arrivalToExit"].append(end-at)
            ages["prepare"].append(ready-scan)
            ages["goodsWait"].append(call-ready)
            ages["readyToDock"].append(native_trips[ix]["dock"]-ready)
        else:
            ages["outTransfer"].append(end-scan)
        lines.append(line)

    trips=[]
    for j,v in enumerate(native_trips):
        check(all(v[k] in ticks for k in ("call","arrive","gate","dock","end")), "trip clock")
        members=[lines[i] for i in v["ids"]]
        manifest=[dict(bills[data["stream"][i][1]],id=lines[i]["id"]) for i in v["ids"]]
        f,plan,spans=verify_geometry(v,fleet,manifest)
        site=members[0]["stop"]
        road=roads.get(site)
        unload=tail["setupS"]+tail["receiptS"]+tail["unloadPerUnitS"]*len(plan["placements"])
        receipt=v["end"]+road["seconds"]+unload if road and road["seconds"] else None
        for o in members:
            o.update(zip(("load_start_s","load_end_s"),spans[o["id"]],strict=True))
            o["receipt_proxy_s"]=receipt
            if receipt is not None:
                ages["receiptFromScan"].append(receipt-o["scan_s"])
        waits=v["dock"]-v["arrive"]
        ages["vehicleWait"].append(waits)
        ages["gateQueue"].append(v["gate"]-v["arrive"])
        ages["dockQueue"].append(v["dock"]-v["gate"]-45)
        ages["ticketsPerTrip"].append(len(members))
        ages["load"].append(v["load"])
        trips.append(dict(id=j,orders=[o["id"] for o in members],truck=f,plan=plan,stop=site,
                     token=v["token"],trigger=v["why"],call_s=v["call"],arrive_s=v["arrive"],
                     gate_s=v["gate"],dock_s=v["dock"],exit_s=v["end"],wait_s=waits,
                     allOnTime=all(o["deadline_s"]>=v["end"] for o in members),
                     volumeRate=v["cube"]/f["limit_mm3"],floorRate=v["area"]/prod(f["mm"][:2]),
                     massRate=v["mass"]/f["payload_g"],road=road,unload_s=unload,receipt_proxy_s=receipt,
                     actual_receipt_s=None,actual_service_deadline_s=None,real_release=False))

    ledger=economics.ledger(lines,trips,as_of_s=result["last"])
    costs=independent_costs(lines,trips)
    shipped=[o for o in lines if o["exit_s"] is not None]
    net=sum(o["netFreightFen"] for o in shipped)
    total=sum(o["freightFen"] for o in shipped)
    check(ledger["costs_fen"]==costs and not ledger["missing_order_counts"] and not ledger["missing_trip_counts"]
          and ledger["net_freight_proxy_fen"]==net and ledger["declared_total_proxy_fen"]==total
          and ledger["contribution_fen"]==net-sum(costs.values()) and
          ledger["declared_contribution_fen"]==total-sum(costs.values()) and
          sum(x["contribution_fen"] for x in ledger["trips"])-sum(ledger["not_dispatched_costs_fen"].values())
             ==ledger["contribution_fen"], "independent cash reconciliation")
    punctual=sum(o["exit_s"]<=o["deadline_s"] for o in shipped)
    check(len(shipped)==result["sent"]==ledger["counts"]["dispatched"] and punctual==result["punctual"]
          and len(shipped)-punctual==ledger["penalty_sensitivity"]["p_coefficient"], "timeliness")
    # Join each operating record once. Units and anchor evidence remain in templates.json.
    fees={row["id"]:row for row in ledger.pop("orders")}
    for row in lines:
        row.pop("units")
        row["account"]=fees[row["id"]]
    for v,acc in zip(trips,ledger.pop("trips"),strict=True):
        check(acc["id"]==v["id"],"trip id")
        v["account"]=acc
    operated=[v for v in trips if v["truck"]["source"]!="SLOT"]
    slot=[v for v in trips if v["truck"]["source"]=="SLOT"]
    metrics=dict(operated=len(operated),slot=len(slot),
        target=sum(v["account"]["gross_target_met"] for v in operated),
        targetDeclared=sum(v["account"]["declared_gross_target_met"] for v in operated),
        positiveSlots=sum(v["account"]["buyer_freight_balance_fen"]>0 for v in slot),
        positiveContribution=sum(v["account"]["contribution_positive"] for v in trips),
        punctualTrips=sum(v["allOnTime"] for v in trips),
        joint=sum(v["account"]["gross_target_met"] and v["allOnTime"] and
                  v["account"]["contribution_positive"] for v in operated),
        byType=dict(Counter(v["truck"]["code"] for v in trips)),
        bySource=dict(Counter(v["truck"]["source"] for v in trips)),
        onboardUnits=sum(len(v["plan"]["placements"]) for v in trips),
        cycles=sum(v["cycles"] for v in native_trips),
        floorFill=sum(v["area"] for v in native_trips)/sum(prod(v["truck"]["mm"][:2]) for v in trips),
        weightFill=sum(v["mass"] for v in native_trips)/sum(v["truck"]["payload_g"] for v in trips),
        cubeFill=sum(v["cube"] for v in native_trips)/sum(v["truck"]["limit_mm3"] for v in trips))
    summary=dict(arm=arm,days=cut//DAY,total=len(rows),sent=len(shipped),punctual=punctual,
        arrival48=sum(a<=LIMIT for a in ages["arrivalToExit"]),zeroFuturePenalty=False,
        handed=result["handed"],last=result["last"],trips=len(trips),
        statuses=dict(Counter(o["path"] for o in lines)),sums=ledger,
        tripStats=metrics,times={k:distribution(x) for k,x in ages.items()},
        ticks=len(clock),capacity=obs,decision=triggers,cut=snapshot(data,result,cut),
        prefixes={str(n):prefix(result,n*DAY) for n in [7,14,30] if n*DAY<=cut},
        disposition="BUSINESS_REJECTED" if len(lines)>punctual or ledger["declared_contribution_fen"]<=0
                     or metrics["target"]<len(operated) else "NOT_VERIFIED",
        actualSafety=None,realProfit=None,dispatchAllowed=False)
    return summary,lines,trips


def independent_costs(lines,trips):
    """Separate arithmetic using the preregistered integer rates. Totes billed per inner tote."""
    c=dict.fromkeys(economics.COST_FIELDS,0)
    for o in lines:
        c["intake_labor"]+=o["intake_people_s"]
        c["preparation_labor"]+=o["prep_people_s"]
        if o["exit_s"] is None:
            c["external_handover"]+=2000
            continue
        c["freight_wait"]+=(o["wait_s"]+17)//18
        for u in o["units"]:
            k=u["carrier"]
            c["packing"]+=500*u["pieces"] if k=="TOTE" else (
                300 if k=="LOOSE" else 3500 if k in ("PALLET","SKID") else 2000)
    for v in trips:
        f=v["truck"]
        if f["source"]=="SLOT":
            c["external_slot"]+=f["slot_cost_fen"]
        else:
            c["transport"]+=f["cost_fen"]
        c["vehicle_check_labor"]+=90
        c["vehicle_wait"]+=(v["wait_s"]*5+2)//3
        c["load_unload_labor"]+=v["plan"]["load_s"]
    return c
