"""Independent reconstruction of time, task exposure, capacity and partial financial bounds."""
from collections import Counter, defaultdict
from decimal import Decimal
from math import ceil, prod
from statistics import median

from .batch import check


def ratio(a,b):
    return a/b if b else None


def sample(seq):
    v=sorted(seq)
    return dict(n=len(v),sum=sum(v),p50=median(v) if v else None,
                p90=v[ceil(.9*len(v))-1] if v else None,p95=v[ceil(.95*len(v))-1] if v else None,
                max=max(v) if v else None,mean=ratio(sum(v),len(v)))


def gap(seconds):
    return max(0,seconds)


def at_cut(orders,time,deadline):
    """Treat open orders as censored, including orders on the exception register."""
    values=[r for r in orders if r["scan"]<=time]
    out=Counter({k:0 for k in ("timely","late","held","queued","lateOpen","lateHeld","exited","exposureS","openAgeS")})
    for row in values:
        closed=row["exit"] is not None and row["exit"]<=time
        elapsed=(row["exit"] if closed else time)-row["scan"]
        out["exposureS"]+=gap(elapsed-deadline)
        if closed:
            out["exited"]+=1
            out["late" if elapsed>deadline else "timely"]+=1
        else:
            held=row["hold"] is not None and row["hold"]<=time
            out["held" if held else "queued"]+=1
            out["openAgeS"]+=elapsed
            out["lateOpen"]+=int(elapsed>deadline)
            out["lateHeld"]+=int(held and elapsed>deadline)
    check(out["exited"]+out["held"]+out["queued"]==len(values),"cut population")
    return dict(at=time,registered=len(values),lateExposure=out["late"]+out["lateOpen"],**out)


def order_times(row, trip, op, horizon, deadline):
    gate=row["exit"]
    review=op[1] if row["kind"]!="AUTO" else None
    values=dict(inboundQueueS=op[0][3]-row["scan"],reviewQueueS=review[3]-review[2] if review else None,
                serviceS=sum(a[4]-a[3] for a in op),processingS=None,stockAndSlotWaitS=None,
                consolidationS=None,cargoWaitS=None,dockQueueS=None,dockServiceS=None,ageAtCutS=None,
                dwellS=None,overdueS=None,exposureAtCutS=None,statusAtCut=None,actualPenaltyFen=None)
    censored=gate is None or gate>horizon
    age=(horizon if censored else gate)-row["scan"]
    values.update(ageAtCutS=age,exposureAtCutS=gap(age-deadline),
                  statusAtCut=("HELD" if row["hold"] is not None and row["hold"]<=horizon else "OPEN") if censored
                  else "LATE" if age>deadline else "TIMELY")
    check(row["decision"]-row["scan"]==values["inboundQueueS"]+(values["reviewQueueS"] or 0)+values["serviceS"],
          "receiving time partition")
    if gate is not None:
        values.update(stockAndSlotWaitS=row["reserved"]-row["decision"],
                      processingS=row["ready"]-row["reserved"],consolidationS=trip["ready"]-row["ready"],
                      cargoWaitS=gap(trip["check"]-trip["ready"]),
                      dockQueueS=trip["back"]-max(trip["check"],trip["ready"]),
                      dockServiceS=gate-trip["back"],dwellS=gate-row["scan"],overdueS=gap(gate-row["scan"]-deadline))
        suffix=("stockAndSlotWaitS","processingS","consolidationS","cargoWaitS","dockQueueS","dockServiceS")
        check(all(values[k]>=0 for k in suffix) and row["decision"]-row["scan"]+
              sum(values[k] for k in suffix)==values["dwellS"],"cargo waiting partition")
    return values


def require_freight(rows):
    # An incomplete receipt cannot support even a one-sided affordability bound.
    check(all(type(r["freightFen"]) is int for r in rows), "missing or invalid freightFen")


def trip_times(t, cfg, truck, fees, road, units, gate_service):
    clock=cfg["downstream"]
    cost=cfg["costs"]
    lines=[fees[key] for key in t["orders"]]
    require_freight(lines)
    freight=sum(r["freightFen"] for r in lines)
    missing=sum(r["reportedTicketFen"] is None for r in lines)
    booked=(sum(r["settledLineFen"] for r in lines) if all(r["settledLineFen"] is not None for r in lines)
            else None)
    ticket_gross=sum(r["reportedTicketFen"] for r in lines) if not missing else None
    core=freight-cost["targetFen"]
    load=[units[k] for k in t["units"]]
    net=sum(u["netG"] for u in load)
    gross=sum(u["grossG"] for u in load)
    outer=sum(prod(u["mm"]) for u in load)
    check(outer==t["outerMm3"] and gross==t["grossG"],"vehicle account")
    wait=gap(t["ready"]-t["check"])
    cargo=gap(t["check"]-t["ready"])
    queue=t["back"]-max(t["ready"],t["check"])
    check(queue>=0 and t["exit"]>t["back"],"invalid truck or dock service interval")
    check(wait*cargo==0 and wait+queue+t["exit"]-t["back"]==t["exit"]-t["check"],"truck waiting partition")
    check(road["paired_before_cutoff_n"]==0 and road["n"]>0,"retrospective scope")
    external=t["check"]-t["arrive"]-gate_service
    check(external>=0 and external+gate_service+wait+queue+t["exit"]-t["back"]==t["exit"]-t["arrive"],
          "vehicle check partition")
    # Gross centre for the envelope-centred diagnostic only. No measured mass centroid.
    longitudinal=sum((loc[1]+u["mm"][0]/2)*u["grossG"] for loc,u in zip(t["placements"],load,strict=True))/gross
    proxy=t["exit"]+road["median_s"]
    unload=clock["setupS"]+clock["unloadPerUnitS"]*len(load)
    return dict(freightFen=freight,sourceSettledLineFen=booked,sourceTicketGrossFen=ticket_gross,
        missingTicketGross=missing,maxQuoteFen=core,nonnegativeQuoteCouldMeet=core>=0,vehicleQuoteFen=None,
        grossProxyFen=None,reportedVehicleGrossFen=None,actualProfitFen=None,actualThresholdMet=None,
        cargoWaitS=cargo,truckWaitS=wait,dockQueueS=queue,truckCheckS=gate_service,outsideWaitS=external,
        cargoWaitBeforeArrivalS=gap(t["arrive"]-t["ready"]),unloadingFixedPoints=None,
        envelopeCentreFromDoorMm=longitudinal,realCentreOfMassMm=None,axleLoads=None,dynamicStability=None,
        waitingForOfferS=t["call"]-t["close"],loadingDockS=t["exit"]-t["back"],
        totalGateS=t["exit"]-t["arrive"],netG=net,tareG=gross-net,
        volumeRate=ratio(outer,truck["limit_mm3"]),payloadRate=ratio(gross,truck["payload_g"]),
        declaredMm3=sum(u["declaredMm3"] for u in load),
        lengthRate=ratio(sum(u["mm"][0] for u in load),truck["mm"][0]),
        proxyArrival=proxy,proxyMin=t["exit"]+road["min_s"],proxyMax=t["exit"]+road["max_s"],
        historicalN=road["n"],unloadServiceS=unload,proxyReceiptNoQueue=proxy+unload+clock["receiptS"],
        actualArrival=None,actualReceipt=None,promisedArrival=None,onTimeDelivery=None)


def lower_bounds(goods, costs, truck, prices):
    """Necessary capacity/revenue conditions. No packing attempts, dispatch changes or optimization."""
    def one(values):
        u=[p for v in values for p in v["units"]]
        length=truck["mm"][0]-2*truck["endMm"]+truck["gapMm"]
        lengths=sum(x["mm"][0]+truck["gapMm"] for x in u)
        return max(ceil(len(u)/truck["maxUnits"]),ceil(sum(x["grossG"] for x in u)/truck["payload_g"]),
                   ceil(sum(prod(x["mm"]) for x in u)/truck["limit_mm3"]),ceil(lengths/length))
    def grouped(fields):
        parts=defaultdict(list)
        for b in goods:
            parts[tuple(b[f] if f in b else b["units"][0]["carrier"] for f in fields)].append(b)
        return sum(one(v) for v in parts.values()),len(parts),sum(
            sum(prices[b["id"]]["freightFen"] for b in v)<costs["targetFen"] for v in parts.values())
    require_freight(prices[b["id"]] for b in goods)
    revenue=sum(prices[b["id"]]["freightFen"] for b in goods)
    units=sum(len(x["units"]) for x in goods)
    capacity=one(goods)
    by_stop,points,short=grouped(["stop"])
    by_family,_,_=grouped(["stop","carrier"])
    allowed=revenue//costs["targetFen"]
    return dict(orders=len(goods),units=units,freightFen=revenue,slotLowerBound=ceil(units/truck["maxUnits"]),
                capacityLowerBound=capacity,singleStopLowerBound=by_stop,sameFamilyLowerBound=by_family,
                minTargetFen=capacity*costs["targetFen"],maxAffordableVehicles=allowed,
                groupsByStop=points,shortEvenByStop=short,
                allCouldMeetNecessaryCondition=allowed>=capacity)


def resource_audit(r, params, sc, cfg):
    """Time-resolved exposures. Busy time is distinct from asset occupancy and paid labor."""
    p=cfg["costs"]
    capacity=dict(params["pools"],REVIEW=sc["review"])
    horizon=params["horizonS"]
    totals={k:Counter(dict(capacity=n,operations=0,activeS=0,occupiedS=0,activeCutS=0,occupiedCutS=0))
            for k,n in capacity.items()}
    per_owner=Counter()
    shifts=defaultdict(Counter)
    for owner,resource,left,right in r["locks"]:
        role=resource.split(".")[0]
        e=totals[role]
        e["occupiedS"]+=right-left
        e["occupiedCutS"]+=gap(min(horizon,right)-left)
    per_action=defaultdict(lambda:Counter(dict(count=0,seconds=0,readyWaitS=0,personS=0)))
    people=p["operatorPools"]
    for owner,op,q,left,right,assets in r["ops"]:
        delta=right-left
        tally=per_action[op];tally.update(count=1,seconds=delta,readyWaitS=left-q)
        for asset in assets:
            role=asset.split(".")[0]
            e=totals[role]
            e.update(operations=1,activeS=delta,activeCutS=gap(min(horizon,right)-left))
            if role in people:
                per_owner[owner]+=delta
                tally["personS"]+=delta
                span=p["assumedShiftS"]
                for j in range(left//span,(right-1)//span+1):
                    shifts[j][role]+=min(right,(j+1)*span)-max(left,j*span)
    for k,x in totals.items():
        check(0<=x["activeS"]<=x["occupiedS"] and 0<=x["activeCutS"]<=x["occupiedCutS"]<=horizon*x["capacity"],
              "busy or held exceeds capacity")
        x["capacityS"]=horizon*x["capacity"]
        x["occupiedShareCut"]=x["occupiedCutS"]/x["capacityS"]
        x["activeShareCut"]=x["activeCutS"]/x["capacityS"]
    person=sum(per_owner.values())
    check(person==sum(sum(v.values()) for v in shifts.values())==
          sum(v["personS"] for v in per_action.values())==sum(totals[k]["activeS"] for k in people),"labor partition")
    wage=Decimal(p["operatorFenPerHourIllustration"])/3600
    check(wage==int(wage),"use exact illustration rate")
    return dict(byRole=totals,byOperation=dict(per_action),byShift=dict(shifts),laborS=person,
                laborCutS=sum(totals[k]["activeCutS"] for k in people),
                illustrationFen=person*int(wage),staffingSavingsFen=None,actualPayrollFen=None),dict(per_owner)


def account(payload, sc, result, cfg, fees, roads):
    people=cfg["costs"]["operatorPools"]
    params=payload["params"]
    limit=params["deadlineS"]
    goods={b["id"]:b for b in payload["tickets"]}
    require_freight(fees[k] for k in goods)
    units={u["id"]:u for b in goods.values() for u in b["units"]}
    by_id={t["id"]:t for t in result["trips"]}
    orders=result["orders"]
    queue=defaultdict(list)
    for op in result["ops"]:
        queue[op[0]].append(op)
    device,effort=resource_audit(result,params,sc,cfg)
    ticket={o["id"]:order_times(o,by_id.get(o["trip"]),queue[o["id"]],params["horizonS"],limit) for o in orders}
    truck={t["id"]:trip_times(t,cfg,params["truck"],fees,roads[t["stop"]],units,params["checkS"])
           for t in result["trips"]}
    for key,q in ticket.items():
        q["directOperatorS"]=effort.get(key,0)+sum(effort.get(u["id"],0) for u in goods[key]["units"])
    for k,item in truck.items():
        item["sharedOperatorS"]=effort.get(k,0)
    check(sum(z["directOperatorS"] for z in ticket.values())+sum(z["sharedOperatorS"] for z in truck.values())==
          device["laborS"],"cost centre reconciliation")
    shipped=[goods[v["id"]] for v in orders if v["exit"] is not None]
    hold=[goods[v["id"]] for v in orders if v["exit"] is None]
    counts=Counter(o["reason"] for o in orders if o["hold"] is not None)
    flows=Counter(o["kind"] for o in orders)
    def measures(rows):
        return dict(n=len(rows),**{k:sum(g[k] for g in rows) for k in ("pieces","weightG","declaredMm3")},
                    freightFen=sum(fees[g["id"]]["freightFen"] for g in rows))
    ship_summary,held_summary,all_summary=measures(shipped),measures(hold),measures(list(goods.values()))
    check(all(ship_summary[k]+held_summary[k]==all_summary[k] for k in all_summary),"all-order reconciliation")
    late=sum(x["overdueS"] is not None and x["overdueS"]>0 for x in ticket.values())
    bound=lower_bounds(shipped,cfg["costs"],params["truck"],fees)
    check(sum(z["freightFen"] for z in truck.values())==ship_summary["freightFen"]==bound["freightFen"],
          "revenue per vehicle")
    check(bound["capacityLowerBound"]<=bound["singleStopLowerBound"]<=bound["sameFamilyLowerBound"]<=len(by_id),
          "invalid fleet bound")
    cuts=[at_cut(orders,row[0],limit) for row in result["cuts"]]
    for w, v in zip(cuts,result["cuts"],strict=True):
        check([w["at"],w["exited"],w["held"]+w["queued"],w["lateExposure"],w["held"]]==v[:5],"cut check")
    roll=dict(orders=len(orders),kinds=flows,held=held_summary,shipping=ship_summary,total=all_summary,
        trips=len(truck),singleBillTrips=sum(len(v["orders"])==1 for v in by_id.values()),
        positiveGateBound=sum(q["nonnegativeQuoteCouldMeet"] for q in truck.values()),
        upperBoundMaxFen=max((x["freightFen"] for x in truck.values()),default=None),
        late=late,timely=len(shipped)-late,lateEligibleShare=ratio(late,len(shipped)),
        timelyAllShare=ratio(len(shipped)-late,len(orders)),holdReasons=counts,
        overflow=sum(o["holdArea"]=="OVERFLOW" for o in orders),
        overflowMm3=sum(goods[o["id"]]["declaredMm3"] for o in orders if o["holdArea"]=="OVERFLOW"),
        lastExit=max((t["exit"] for t in by_id.values()),default=None),lastDecision=max(o["decision"] for o in orders),
        engineLast=result["last"],cuts=cuts,fleetBound=bound,
        humanS=device["laborS"],laborCutS=device["laborCutS"],illustrationFen=device["illustrationFen"],
        reviewCount=device["byRole"]["REVIEW"]["operations"],humanInterventions=sum(device["byRole"][r]["operations"] for r in people),
        handledUnits=sum(len(q["units"]) for q in by_id.values()),byCarrier=Counter(u["carrier"] for b in shipped for u in b["units"]),
        truckWaitCount=sum(v["truckWaitS"]>0 for v in truck.values()),cargoWaitCount=sum(v["cargoWaitS"]>0 for v in truck.values()),
        dockQueueCount=sum(v["dockQueueS"]>0 for v in truck.values()),
        outsideWaitCount=sum(v["outsideWaitS"]>0 for v in truck.values()),
        withoutActualQuote=sum(v["vehicleQuoteFen"] is None for v in truck.values()),actualMargin=None,
        actualPenalty=None,actualDeliveryOnTimeRate=None)
    roll["ticketMetrics"]={k:sample(z[k] for z in ticket.values() if z[k] is not None) for k in
            ("inboundQueueS","reviewQueueS","stockAndSlotWaitS","processingS","consolidationS",
             "cargoWaitS","dockQueueS","dockServiceS","dwellS","overdueS","exposureAtCutS","directOperatorS")}
    roll["truckMetrics"]={k:sample(z[k] for z in truck.values()) for k in
            ("cargoWaitS","cargoWaitBeforeArrivalS","truckWaitS","dockQueueS","loadingDockS","truckCheckS",
             "outsideWaitS","waitingForOfferS",
             "totalGateS","volumeRate","payloadRate","lengthRate","unloadServiceS","tareG")}
    roll["consumables"]=dict(wrapAndLabels=sum(len(b["units"]) for b in shipped if b["kind"]=="AUTO"),
         unitsLoaded=sum(len(t["units"]) for t in by_id.values()),securements=len(truck),proxyUnloads=len(truck))
    roll["queuePeaks"]={
        "outsideTrucks":peak([(x["arrive"],x["check"]-params["checkS"],1) for x in by_id.values()]),
        "awaitingReview":peak([(a[2],a[3],1) for a in result["ops"] if a[1]=="REVIEW"]),
        "admissionTickets":peak([(o["decision"],o["reserved"],1) for o in orders if o["reserved"] is not None]),
        "admissionMm3":peak([(o["decision"],o["reserved"],goods[o["id"]]["declaredMm3"]) for o in orders
                             if o["reserved"] is not None])}
    return dict(summary=roll,orders=ticket,trips=truck,resources=device)


def peak(intervals):
    events=Counter()
    for a,b,value in intervals:
        check(0<=a<=b and value>=0,"queue interval")
        events[a]+=value
        events[b]-=value
    n=high=0
    first=None
    for t,d in sorted(events.items()):
        n+=d
        if n>high:
            high,first=n,t
    check(n==0,"unclosed queue")
    return dict(peak=high,first=first)
