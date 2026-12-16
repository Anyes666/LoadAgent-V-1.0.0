"""Reconcile fixed event streams with observed constraints. No dispatch or invented cost rates."""
from collections import Counter, defaultdict
from math import prod, ceil
from statistics import median
from .accounting import gap, sample
from .batch import check

CATEGORIES=("stockOnlyS","stageOnlyS","bothS")


def wait_states(tickets, orders, stock, leases, capacity):
    """Per-ticket obstruction exposure from end-of-tick balances, no double-counting.

    The event model tries whole orders in arrival-of-decision order. A ticket
    waiting after all matching attempts must be short of at least one input.
    """
    changes=defaultdict(list)
    for t,kind,delta,balance,who in stock:
        changes[t].append(("inventory",(kind,delta,balance)))
    times=Counter()
    for _,code,a,b in leases:
        if code.startswith("STAGE."):
            times[a]+=1
            times[b]-=1
            changes[a]
            changes[b]
    wait={}
    for o in orders:
        if o["reserved"] is None:
            continue
        key=o["id"]
        check(o["decision"]<=o["reserved"],"allocation before decision")
        wait[key]=dict.fromkeys(CATEGORIES,0)
        if o["decision"]<o["reserved"]:
            changes[o["decision"]].append(("enqueue",key))
            changes[o["reserved"]].append(("leave",key))
    inventory=Counter()
    open_list=set()
    at=0
    busy=0
    stage_seconds=0
    full_seconds=0
    for t in sorted(changes):
        step=t-at
        check(step>=0,"time rewind")
        stage_seconds+=busy*step
        full_seconds+=int(busy==capacity)*step
        if step:
            for key in open_list:
                units=tickets[key]["units"]
                shortage=inventory[units[0]["carrier"]]<len(units)
                space=capacity-busy<len(units)
                check(shortage or space,"headroom at both gates during wait")
                reason="bothS" if shortage and space else "stockOnlyS" if shortage else "stageOnlyS"
                wait[key][reason]+=step
        for label,arg in changes[t]:
            if label=="inventory":
                kind,delta,balance=arg
                inventory[kind]+=delta
                check(inventory[kind]==balance and balance>=0,"carrier stock arithmetic")
            elif label=="enqueue":
                open_list.add(arg)
            else:
                open_list.remove(arg)
        busy+=times[t]
        check(0<=busy<=capacity,"invalid stage occupancy")
        at=t
    check(not (open_list or busy),"unfinished stage exposure")
    for o in orders:
        if o["id"] in wait:
            check(sum(wait[o["id"]].values())==o["reserved"]-o["decision"],"missing or duplicate delay")
    return wait,dict(stageSeconds=stage_seconds,fullStageSeconds=full_seconds)


def factor_exposure(payload, row, book):
    t={b["id"]:b for b in payload["tickets"]}
    p=payload["params"]
    wait,metrics=wait_states(t,row["orders"],row["stock"],row["locks"],p["stageCount"])
    stage={x[0]:x[2:] for x in row["locks"] if x[1].startswith("STAGE.")}
    finish={job[0]:job[4] for job in row["ops"] if job[1] in ("TRANSFER","FORM_TRANSFER")}
    check(stage.keys()==finish.keys(),"incomplete staging checks")
    metrics.update(reservationBeforePhysicalS=sum(finish[u]-a for u,(a,b) in stage.items()),
                   afterPlacementToPickupS=sum(b-finish[u] for u,(a,b) in stage.items()))
    check(metrics["reservationBeforePhysicalS"]+metrics["afterPlacementToPickupS"]==metrics["stageSeconds"]==
        book["resources"]["byRole"]["STAGE"]["occupiedS"],"staging split")
    check(all(a<=finish[u]<b for u,(a,b) in stage.items()),"invalid reservation")
    for o in row["orders"]:
        if o["id"] not in wait:
            continue
        k=o["id"]
        ledger=book["orders"][k]
        rec=wait[k]
        rec.update(receiveQueueS=ledger["inboundQueueS"],reviewQueueS=ledger["reviewQueueS"] or 0,
                   serviceS=ledger["serviceS"],processingS=ledger["processingS"],
                   consolidationS=ledger["consolidationS"],cargoWaitS=ledger["cargoWaitS"],
                   dockQueueS=ledger["dockQueueS"],dockServiceS=ledger["dockServiceS"])
        check(sum(rec.values())==o["exit"]-o["scan"],"incomplete dwell partition")
    keys=next(iter(wait.values())).keys()
    def aggregate(ids):
        vals=[wait[k] for k in ids]
        d={field:dict(seconds=sum(z[field] for z in vals),positive=sum(z[field]>0 for z in vals))
           for field in keys}
        return dict(orders=len(vals),durationS=sum(v["seconds"] for v in d.values()),parts=d,
                    waitedForEither=sum(sum(v[h] for h in CATEGORIES)>0 for v in vals))
    total=aggregate(wait)
    check(total["durationS"]==book["summary"]["ticketMetrics"]["dwellS"]["sum"],"all dispatched seconds")
    # First milestone at which the 48 h limit is already strictly exceeded.
    over_by_step=Counter()
    trips={z["id"]:z for z in row["trips"]}
    for o in row["orders"]:
        if o["exit"] is None:
            continue
        time=o["scan"]+p["deadlineS"]
        tr=trips[o["trip"]]
        for key,value in [("decision",o["decision"]),("reserve",o["reserved"]),("ready",o["ready"]),
            ("wholeTruck",tr["ready"]),("readyAndChecked",max(tr["ready"],tr["check"])),
            ("calledToDock",tr["back"]),("exit",o["exit"])]:
            if value>time:
                over_by_step[key]+=1
                break
    check(sum(over_by_step.values())==book["summary"]["late"],"late milestone")
    return dict(staging=metrics,allDepartures=total,
               auto=aggregate(k for k in wait if t[k]["kind"]=="AUTO"),
               fixture=aggregate(k for k in wait if t[k]["kind"]=="FORM"),
               late=aggregate(k for k in wait if book["orders"][k]["overdueS"]>0),
               firstPastDeadline=over_by_step),wait


def held_breakdown(payload,row):
    ticket={b["id"]:b for b in payload["tickets"]}
    by_reason=defaultdict(Counter)
    areas=defaultdict(Counter)
    for o in row["orders"]:
        if o["exit"] is not None:continue
        r=ticket[o["id"]]
        for c in (by_reason[o["reason"]],areas[o["holdArea"]]):
            c.update(orders=1,pieces=r["pieces"],weightG=r["weightG"],declaredMm3=r["declaredMm3"])
    return dict(reasons=dict(by_reason),areas=dict(areas))


def physical_basis(payload,row,book,prices,roads):
    by={u["id"]:u for r in payload["tickets"] for u in r["units"]}
    all_work=[by[u] for v in row["trips"] for u in v["units"]]
    batches=book["summary"]
    truck=payload["params"]["truck"]
    seats=Counter()
    lines=Counter()
    for tr in row["trips"]:
        pieces=roads[tr["stop"]]["n"]
        seats[pieces]+=1
        lines[len(tr["units"])]+=1
    material=Counter()
    for u in all_work:
        material[u["carrier"]]+=u["tareG"]
    ends=truck["endMm"]*2
    lengths=sum(u["mm"][0]+truck["gapMm"] for u in all_work)
    cap=truck["mm"][0]-ends+truck["gapMm"]
    gross=sum(u["grossG"] for u in all_work)
    space=sum(prod(u["mm"]) for u in all_work)
    min_numbers=dict(byLength=ceil(lengths/cap),byUnits=ceil(len(all_work)/truck["maxUnits"]),
                     byVolume=ceil(space/truck["limit_mm3"]),byMass=ceil(gross/truck["payload_g"]))
    check(max(min_numbers.values())==batches["fleetBound"]["capacityLowerBound"],"independent truck bound")
    check(gross==sum(material.values())+batches["shipping"]["weightG"] and
          space==sum(t["outerMm3"] for t in row["trips"]),"loading denominators")
    credited=count=0
    for order in row["orders"]:
        if order["exit"] is not None:
            continue
        if order["holdArea"]=="OVERFLOW":count+=1
        if order["holdArea"]=="HOLD":credited+=1
    check(count==batches["overflow"] and credited+count==batches["held"]["n"],"retention split")
    # Report counts per fixed flow. No loss, waiting or labor rate is sourced here.
    demand={k:sum(item["carrier"]==k for item in all_work) for k in payload["params"]["stock"]}
    unknown={k:None for k in ("procuredVehicleCost","actualWaitingFees","actualWages","equipmentEnergy",
              "operatorIdleCost","consumables","storage","extraHandling","delayPenalty","actualNetProfit")}
    tripdata=book["trips"].values()
    by_kind={}
    for k in demand:
        selected=[u for u in all_work if u["carrier"]==k]
        relevant=[v for v in row["trips"] if v["carrier"]==k]
        late=[b for v in relevant for b in v["orders"] if book["orders"][b]["overdueS"]>0]
        by_kind[k]=dict(tickets=sum(len(v["orders"]) for v in relevant),units=len(selected),trips=len(relevant),
            late=len(late),netG=sum(u["netG"] for u in selected),tareG=material[k],
            pieces=sum(u["pieces"] for u in selected),outerMm3=sum(prod(u["mm"]) for u in selected),
            declaredMm3=sum(u["declaredMm3"] for u in selected),tareOverCargo=sum(u["tareG"]>u["netG"] for u in selected))
    check(sum(q["late"] for q in by_kind.values())==batches["late"] and
          sum(q["netG"] for q in by_kind.values())==batches["shipping"]["weightG"],"carrier split")
    return dict(volumeMm3=space,grossG=gross,deadweightByKindG=material,deadweightG=sum(material.values()),byKind=by_kind,
           rowNumeratorMm=lengths,rowDenominatorMm=cap,lowerBounds=min_numbers,loadsPerTrip=lines,unitsByKind=demand,
           waitedForLaterOffer=sum(z["waitingForOfferS"]>0 for z in tripdata),
           offerWait=sample(z["waitingForOfferS"] for z in tripdata),
           roadRecordN_to_tripCount=seats,
           singleRoadSampleTrips=seats[1],demands=dict(crewPersonS=book["resources"]["laborS"],
           dockHoldS=book["resources"]["byRole"]["DOCK"]["occupiedS"],
           vehicleOnSiteIncludingExternalS=sum(z["totalGateS"] for z in tripdata),
           closedLateOrders=batches["late"],assumedUnloads=sum(z["unloadServiceS"] for z in tripdata)),
           actual=unknown,illustrationHourlyFen=prices["operatorFenPerHourIllustration"],
           positiveSupplyTransactions=sum(1 for x in row["stock"] if x[2]>0),
           negativeSupplyTransactions=sum(1 for x in row["stock"] if x[2]<0))


def pairing(books,ids):
    def start(k,tag):
        b=books[tag]["orders"][k]
        return b["dwellS"]
    tags=("BASE","C202","C303")
    keys={k for k in ids if start(k,"BASE") is not None}
    check(all({k for k in ids if start(k,t) is not None}==keys for t in tags),"clock changed coverage")
    status=Counter(sum(books[t]["orders"][k]["overdueS"]>0 for t in tags) for k in keys)
    spread=sample(max(start(k,t) for t in tags)-min(start(k,t) for t in tags) for k in keys)
    def pair(l,r):
        common=sorted(k for k in ids if start(k,l) is not None and start(k,r) is not None)
        delta=[start(k,r)-start(k,l) for k in common]
        return dict(common=len(common),longer=sum(d>0 for d in delta),same=delta.count(0),shorter=sum(d<0 for d in delta),
                    deltaMedianS=median(delta),toLate=sum(not books[l]["orders"][k]["overdueS"] and
                      books[r]["orders"][k]["overdueS"]>0 for k in common),
                    toTimely=sum(bool(books[l]["orders"][k]["overdueS"]) and
                      not books[r]["orders"][k]["overdueS"] for k in common))
    return dict(threeClocks=dict(eligible=len(keys),lateInNClocks={str(i):status[i] for i in range(4)},
        switched=status[1]+status[2],dwellSpreadS=spread),
        BOX_BASE=pair("BOX","BASE"),BASE_ONE=pair("BASE","ONE"),LEGACY_BOX=pair("LEGACY","BOX"))
