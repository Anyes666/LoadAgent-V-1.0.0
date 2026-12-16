"""Buyer and direct operator accounts. No observed third-party departure, collection or tariff."""
from collections import Counter,defaultdict
from . import billing,flow
from .archive import check
from .pack import ceil
DAY=86400
MAIN=("single","purchase","billable","q50")

def stats(values):
    a=sorted(values)
    n=len(a)
    return dict(n=n,total=sum(a),min=a[0] if n else None,median=a[(n-1)//2] if n else None,
                p95=a[ceil(95*n,100)-1] if n else None,max=a[-1] if n else None)

def share(fen,ids,grams):
    """Whole vehicle invoice apportioned for reconciliation only. Final residual by remainder then row."""
    total=sum(grams[i] for i in ids)
    base={i:fen*grams[i]//total for i in ids}
    order=sorted(ids,key=lambda i:(-(fen*grams[i]%total),i))
    for i in order[:fen-sum(base.values())]:
        base[i]+=1
    return base

def book(policy,grid,books,revenue,fixed):
    rates=policy["prices"]
    ref=grid["single"]["purchase"]["billable"]["q50"]
    val=billing.grid(books,grid)
    primary=[]
    for item in val:
        item["directBalanceFen"]=revenue-fixed["direct"]-item["totalFen"]
        item["rosterBalanceFen"]=revenue-fixed["roster"]-item["totalFen"]
        if (item["group"],item["position"],item["mechanism"],item["level"])==MAIN:
            primary.append(item)
    check(len(primary)==1 and primary[0]["rate"]==ref,"main rate selection")
    # A zero residual cannot pay missing items. Also publish the strictly positive threshold.
    boundary={side:{k:billing.break_even(books,k,revenue-cost-1) for k in rates["mechanisms"]}
              for side,cost in fixed.items()}
    return primary[0],val,boundary

def cost_model(data,arm,res,bills,stream,rates,econ,swept,roads,design,destinations=None):
    h=data["horizon"]
    rows=res["events"]
    p=arm["plans"]
    jobs={i:t["jobs"] for i,t in enumerate(p)}
    check(len(stream)>=len(rows)==len(data["stream"]),"volume")
    wage=econ["labor_fen_per_person_hour"]
    wc=econ["vehicle_wait_fen_per_truck_hour"]
    hc=econ["freight_wait_fen_per_ticket_hour"]
    check(wage==3600 and hc==200 and wc==6000 and econ["gross_target_fen"]==300000,"legacy schedule")
    pack=econ["packing_fen_per_unit"]
    costUnit={"FRAME":pack["SKID"],"BUNDLE":pack["TOTE"],"SKID":pack["SKID"]}
    rate=rates["single"]["purchase"]["billable"]["q50"]
    bought=[]
    line=[]
    groups=defaultdict(Counter)
    daily=defaultdict(Counter)
    times=defaultdict(list)
    pending=Counter()
    delayed=Counter()
    raw_wait=Counter()
    excess=Counter()
    free=Counter()
    busy=Counter()
    for i,((ar,j),ev) in enumerate(zip(data["stream"],rows,strict=True)):
        s=stream[i]; b=bills[j]; plan=p[j]
        check(s["base"]==b["id"] and s["arrival_s"]==ar,"mapping")
        ready,call,end,trip,slot,*starts=ev
        scan=starts[1]+jobs[j][1]["seconds"]
        paid=0
        last=ar
        late=end-scan>design["cutoff_s"]
        for op,begin in zip(jobs[j],starts,strict=True):
            if begin<0:continue
            dt=op["seconds"]
            check(begin>=last,"monotone jobs")
            raw_wait[op["op"]]+=begin-last
            if late:excess[op["op"]]+=begin-last
            for name in op["roles"]:
                busy[name]+=dt
                if name in flow.PEOPLE:paid+=dt
            last=begin+dt
        if plan["bulk"]:
            n=next(iter(plan["stock"].values()))
            supplies=costUnit[b["kind"]]*n
        else:
            supplies=0
        buyer=trip<0
        meta=roads.get(b["stop"])
        travel=meta["seconds"] if meta else None
        stop=(destinations or {}).get(i)
        if destinations is not None:
            check(bool(stop)==(trip>=0),"terminal assignment")
        receipt=stop["complete"] if stop else None if travel is None else end+travel
        if receipt is not None:
            times["road"].append(receipt-end)
            times["toProxy"].append(receipt-ar)
        if buyer:
            bought.append(plan["book"])
            fare=billing.price(plan["book"],"billable",rate)
            transfer=econ["handover_fen_per_ticket"]
            free["afterHandoverS"]+=end-last
            times["afterHandover"].append(end-last)
        else:
            fare=transfer=0
            last=end
        waits=ceil((call-ready)*hc,3600)
        def clock(name,t):
            times[name].append(t)
        clock("preScan",scan-ar)
        clock("unload",starts[0]-ar)
        clock("scanToReady",ready-scan)
        clock("readyToCall",call-ready)
        clock("scanToExit",end-scan)
        clock("fromArrival",end-ar)
        if late:
            delayed["total"]+=1
            delayed["owned" if not buyer else "prepared" if plan["bulk"] else "external"]+=1
            delayed["seconds"]+=end-scan-design["cutoff_s"]
        if end>=h:
            label=("waitingUnload" if starts[0]>=h else "scanning" if scan>=h else
                   "processing" if ready>=h else "ready" if call>=h else
                   "loading" if not buyer else "handover" if last>=h else "withCarrier")
            pending[label]+=1
            pending["overdue"]+=int(scan+design["cutoff_s"]<h)
        route="DIRECT" if not buyer else "RISK" if b["hard"] else "SPECIAL" if b["channel"]=="EXPERT" else (
            "FALLBACK" if plan["bulk"] else "NORMAL")
        line.append(dict(i=i,ready=ready,scan=scan,call=call,originRelease=last,exit=end,slot=slot,trip=trip,
                        proxy=receipt,route=route,paidS=paid,pack=supplies,transfer=transfer,freightWait=waits,
                        destination=stop["unloadFen"] if stop else 0,stopTime=stop["stopFen"] if stop else 0,
                        transport=fare,vehicleWait=0,vehicleLabor=0,net=b["netFreightFen"],gross=b["freightFen"],
                        assignedG=plan["book"][1],qty=b["pieces"],weightG=b["weightG"],mm3=b["declaredMm3"],
                        late=int(late),arrivalLate=int(end-ar>design["cutoff_s"])))
    masses=[x["assignedG"] for x in line]
    truck=data["truck"]
    for trip in res["trips"]:
        driver_wait=trip["dock"]-trip["arrival"]
        times["vehicleWait"].append(driver_wait)
        worker=(trip["exit"]-trip["dock"])*len(set(data["rules"]["dockRoles"])&set(flow.PEOPLE))
        for name,fen in (("vehicleWait",ceil(driver_wait*wc,3600)),("transport",truck["cost_fen"]),
                         ("vehicleLabor",ceil(worker*wage,3600))):
            for i,x in share(fen,trip["ids"],masses).items():
                line[i][name]=x
        for role in data["rules"]["dockRoles"]:
            busy[role]+=trip["exit"]-trip["dock"]
        busy["GATE"]+=data["rules"]["gate"]
        busy["PARK"]+=driver_wait
    for name in flow.PEOPLE:
        check(busy[name]==swept["pools"][name]["seconds"],"person ledger mismatch")
    check(swept["laborSeconds"]==sum(x["paidS"]+x["vehicleLabor"] for x in line),
          "labor conservation at one fen/second")
    total=Counter()
    for x in line:
        x["directCost"]=sum(x[k] for k in ("paidS","pack","transfer","freightWait","transport","destination","stopTime",
                                            "vehicleWait","vehicleLabor"))
        x["netContribution"]=x["net"]-x["directCost"]
        x["grossContribution"]=x["gross"]-x["directCost"]
        co=Counter({k:x[k] for k in ("paidS","pack","transfer","freightWait","transport","vehicleWait","destination","stopTime",
             "vehicleLabor","net","gross","late","arrivalLate","directCost","netContribution","grossContribution",
             "qty","weightG","mm3")})
        co["count"]=1
        co["receiptKnown"]=int(x["proxy"] is not None)
        co["releasedInHorizon"]=int(x["originRelease"]<h)
        co["departedInHorizon"]=int(x["exit"]<h)
        co["proxyInHorizon"]=int(x["proxy"] is not None and x["proxy"]<h)
        co["netAtProxyInHorizon"]=co["proxyInHorizon"]*x["net"]
        total.update(co)
        groups[x["route"]].update(co)
        daily[1+stream[x["i"]]["day"]].update(co)
    n=len(rows)
    check(total["count"]==n==sum(v["count"] for v in groups.values()) and
          n-total["late"]==res["onTime"] and total["late"]==delayed["total"] and
          sum(pending[k] for k in pending if k!="overdue")+total["departedInHorizon"]==n,"cohort accounting")
    # Count entire eight-hour shifts through the later of horizon and release by this warehouse.
    # The planned roster includes all roles in the declared process, even when no FTL was called.
    shift=8*3600
    staffed={r for plan in p for job in plan["jobs"] for r in job["roles"] if r in flow.PEOPLE}
    if arm["full"]:staffed.update(set(data["rules"]["dockRoles"])&set(flow.PEOPLE))
    planned=sum(arm["pools"][k] for k in staffed)
    stop=max(h,max(x["originRelease"] for x in line))
    shifts=ceil(stop,shift)
    roster=ceil(planned*shifts*shift*wage,3600)
    full=ceil(sum(arm["pools"][r] for r in flow.PEOPLE)*shifts*shift*wage,3600)
    labor=total["paidS"]+total["vehicleLabor"]
    check(roster>=labor and full>=roster,"roster undercounts service")
    base=total["directCost"]-total["transport"]+len(res["trips"])*truck["cost_fen"]
    fixed=dict(direct=base,roster=base+roster-labor)
    main,alternatives,boundary=book(design,rates,bought,total["net"],fixed)
    check(main["directBalanceFen"]==total["netContribution"] and
          main["totalFen"]+len(res["trips"])*truck["cost_fen"]==total["transport"],"fare identity")
    finances=dict(purchaseFen=main["totalFen"],directVehicleFen=total["transport"]-main["totalFen"],
         rosterFen=roster,hiredPositions=planned,roles=sorted(staffed),shifts=shifts,serviceS=stop,
         grossUpperDirectFen=total["grossContribution"],grossUpperRosterFen=total["grossContribution"]+labor-roster,
         netDirectFen=total["netContribution"],netRosterFen=total["netContribution"]+labor-roster,
         netFullRosterFen=total["netContribution"]+labor-full,
         laborFen=labor,allRolesFen=full,bookBudgetFen=total["net"]-fixed["roster"],
         allSourceCashFen=None,registeredTripMarginFen=None,actualPenaltyFen=None,actualProfitFen=None)
    # Counterfactual shortfall if no evidence of purchased service is accepted. Do not turn
    # missing knowledge into a claim of free transport or a zero realized cost.
    own=groups["DIRECT"]
    finances["internalOnlyNetFen"]=own["net"]-own["directCost"]
    finances["noOutsourceRevenueFen"]=own["net"]-fixed["roster"]
    finances["noOutsourcePaidExposureFen"]=own["net"]-fixed["roster"]-main["totalFen"]
    return dict(totals=dict(total),groups={k:dict(v) for k,v in groups.items() if v["count"]},
         byDay={str(k):dict(v) for k,v in sorted(daily.items())},finances=finances,
         conditional=dict(everyReceiptAssumed=True,missingRoad=n-total["receiptKnown"],
               simulatedReceiptByCut=total["proxyInHorizon"],simulatedExitByCut=total["departedInHorizon"],
               realTripsConfirmed=0,realProfitConfirmed=False,realClockConfirmed=False),
         pending=dict(pending),late=dict(delayed),waitS=dict(raw_wait),lateWaitS=dict(excess),
         times={k:stats(v) for k,v in times.items()},boundaries=boundary,prices=alternatives),line
