"""Conservation, carrier capacity, full-denominator revenue and duty accounting."""
from collections import Counter, defaultdict
from .archive import check
from .shared import ceildiv, DESIGN, DELAY, DEADLINE, GOAL
from .mirror import demand
from . import layout
from experiments.linyi_calibration.billing import price

def charged(secs):
    return ceildiv(max(0,secs)*DESIGN["storageFenPerHour"],3600)

def dist(values):
    v=sorted(values)
    return dict(n=len(v),total=sum(v),max=v[-1] if v else None,
                **{f"p{k}":v[ceildiv(k*len(v),100)-1] if v else None for k in (50,90,95,99)})

def prep_cost(p,eco):
    rate=eco["packing_fen_per_unit"]
    return rate[dict(BUNDLE="TOTE",FRAME="SKID",LOOSE="LOOSE",SKID="SKID")[p["kind"]]]*len(p["units"])

def summarize(rows,fields):
    return {key:sum(z[key] for z in rows) for key in fields}

def ledger(ctx, scenario, result):
    key,arm,calendar=[scenario[k] for k in ("id","arm","calendar")]
    observed=key=="R"
    exclusive=key=="M1"
    frozen,events=ctx["warehouse"][arm]
    m,ps,orders,eco=ctx["model"],ctx["profiles"],ctx["orders"],ctx["eco"]
    pools=ctx["pools"]
    truck=ctx["vehicle"]
    offers=m["calendars"][calendar]
    finance=ctx["base"][str(ctx["days"])+"_"+arm]["account"]["finances"]
    n=len(frozen)
    selected=defaultdict(list)
    tickets=[]
    timebank=defaultdict(list)
    by_reason=Counter()
    group=defaultdict(Counter)
    docs=[]
    for i,(x,ev,q,a) in enumerate(zip(frozen,events,m["layers"][arm],result["events"],strict=True)):
        status,b,start,stop,exit=a
        o=orders[i]
        p=ps[o["base"]]
        admitted=o["arrival_s"]
        deadline=x["scan"]+DEADLINE
        release=x["originRelease"]
        number=q[6 if observed else 2]
        demand_g,cube,_,work,dx=demand(q,observed)
        by_reason[status]+=1
        check(deadline==q[1] and release==q[0] and 1<=status<=7,"identity mismatch")
        ok=status==1
        book=None
        paid=credit=upper=0
        route_s=ctx["road"].get(p["stop"],{}).get("seconds")
        eta=None
        pre=ev[5]-admitted
        post=max(0,(exit if ok else deadline+1)-release)
        # R is a geometry counterfactual. Screen single-ticket capacity before costing prepared units.
        extra_pack=prep_cost(p,eco) if observed and number>=0 and status in (1,6) else 0
        if ok:
            check(not exclusive and 0<=b<len(offers),"invalid service")
            cut,pool=offers[b]
            check(number==pool and pools[pool]["key"].split("/")[0]==p["stop"]
                  and release<=cut<=start<stop<=exit-DESIGN["gateS"]
                  and stop-start==work and exit==cut+DELAY<=deadline
                  and x["scan"]<=exit,"service sequence or destination")
            if observed:
                check(layout.eligible(p) and pools[pool]["anchor"],"inadmissible reference ticket")
            else:
                expected=p["risk"] if p["channel"]=="ISO" else p["channel"]
                check(pools[pool]["key"].split("/")[1]==expected,"mixed service class")
            selected[b].append(i)
            book=[cube,demand_g,1]
            paid=price(book,"billable",ctx["rate"])
            credit=x["net"]
            upper=x["gross"]
            eta=exit+route_s if route_s is not None else None
            timebank["outbound"].append(exit-x["scan"])
            timebank["intakeToExit"].append(exit-admitted)
            timebank["afterReleaseServed"].append(exit-release)
            if eta is not None:
                timebank["road"].append(route_s)
                timebank["scanToProxy"].append(eta-x["scan"])
        else:
            check((b,start,stop,exit)==(-1,-1,-1,-1),"phantom departure")
        timebank["arrivalToUnload"].append(pre)
        if not exclusive:
            timebank["readyToHandoff"].append(x["call"]-x["ready"])
            timebank["afterReleaseAll"].append(post)
        check(charged(x["call"]-x["ready"])==x["freightWait"] and x["transfer"]==eco["handover_fen_per_ticket"],"fees")
        record=dict(i=i,order=o["id"],base=o["base"],day=o["day"],lane=p["lane"],point=p["stop"],
            channel=p["channel"],risk=p["risk"],route=x["route"],kind=p["kind"],status=status,
            arrival=admitted,unload=ev[5],scan=x["scan"],limit=deadline,ready=x["ready"],
            call=x["call"] if not exclusive else None,handover=release if not exclusive else None,
            cutoff=offers[b][0] if ok else None,bus=b if ok else None,
            loadStart=start if ok else None,loadEnd=stop if ok else None,exit=exit if ok else None,
            roadProxyS=route_s if ok else None,etaProxy=eta,receipt=None,finalSafety=None,
            pool=number if not exclusive and number>=0 else None,
            qty=x["qty"],grams=x["weightG"],cube=x["mm3"],book=book,work=work if ok else 0,
            length=dx if ok else 0,paidS=x["paidS"],packing=x["pack"]+extra_pack,
            netInput=x["net"],grossInput=x["gross"],net=credit,gross=upper,
            transfer=0 if exclusive else x["transfer"],readyWait=0 if exclusive else x["freightWait"],
            preWait=charged(pre),postWait=0 if exclusive else charged(post),price=paid,penalty=None)
        tickets.append(record)
        for dim in ("day","point","lane","channel","route","risk"):
            group[(dim,str(record[dim]))].update(dict(n=1,sent=int(ok),unserved=int(not ok),qty=x["qty"],g=x["weightG"],
                mm3=x["mm3"],sentQty=x["qty"]*int(ok),sentG=x["weightG"]*int(ok),sentMm3=x["mm3"]*int(ok),
                net=credit,freight=paid))
    vehicles=[]
    peaks=Counter()
    concurrent=Counter()
    used_peak=Counter()
    unused_fee=reserved=0
    used_blocks=Counter()
    for b,(cut,k) in enumerate(offers):
        p=pools[k]
        cap=p["cap"]
        departure=cut+DELAY
        ids=sorted(selected.get(b,()),key=lambda i:tickets[i]["loadStart"])
        # Full take-or-pay stress on listed offers, excluding any unexercised flexible option.
        reserve=price([cap[1],cap[0],1],"billable",ctx["rate"])
        reserved+=reserve
        peaks[cut]+=1
        check(departure<=max_deadline(ctx,arm),"beyond observed expiry")
        if not ids:
            unused_fee+=p["fee"]
            continue
        used_peak[cut]+=1
        begin=cut+DESIGN["checkDockS"]
        load=[0]*5
        sums=Counter()
        for i in ids:
            t=tickets[i]
            check(begin==t["loadStart"] and t["cutoff"]==cut,"overlapping load")
            begin=t["loadEnd"]
            concurrent[t["loadStart"]]+=1
            concurrent[t["loadEnd"]]-=1
            for axis,amount in enumerate(demand(m["layers"][arm][i],observed)):
                load[axis]+=amount
            sums.update(dict(net=t["net"],gross=t["gross"],purchase=t["price"],qty=t["qty"]))
        check(all(0<=u<=v for u,v in zip(load,cap,strict=True)) and begin<=departure-DESIGN["gateS"],"overbooked")
        if result["blocks"][b]>=0:
            nextrow=m["layers"][arm][result["blocks"][b]]
            deficits=[label for label,u,v,h in zip(("weight","cube","count","work","length"),load,cap,
                demand(nextrow,observed),strict=True) if u+h>v]
            check(deficits,"missing blocking dimension")
            used_blocks.update(deficits)
        if observed:
            proof=layout.place(truck,p["preload"],[(i,ps[tickets[i]["base"]]) for i in ids])
            check(proof["ok"] and proof["legs"][1]["mass_g"]==load[0]+p["oldG"],"fixed coordinate witness failed")
            docs.append(dict(bus=b,**proof))
        wait=ceildiv(DELAY*eco["vehicle_wait_fen_per_truck_hour"],3600)
        labor=(2*load[3]+eco["vehicle_check_person_s"])*DESIGN["sellerTimeFenPerPersonS"]
        extra=wait+labor
        inc=sums["purchase"]-extra
        topup=max(0,-inc)
        reserved+=max(0,sums["purchase"]-reserve)
        after=p["margin"]+inc if observed else None
        diff=p["diff"]+inc if observed else None
        vehicles.append(dict(bus=b,pool=k,poolKey=p["key"],ids=ids,cut=cut,departure=departure,load=load,
                   cap=cap,**sums,extra=extra,vehicleWait=wait,labor=labor,inc=inc,topup=topup,
                   fullFee=p["fee"],minBase=max(0,GOAL-inc),minOther=max(0,p["fee"]+GOAL-inc),
                   after=after,diffAfter=diff,goalBoth=min(after,diff)>=GOAL if observed else None,
                   confirmedMargin=None,safety=None,preloadRef=p["anchor"],loadCertified=None))
    busy=peak=0
    for s in sorted(concurrent):
        busy+=concurrent[s]
        peak=max(peak,busy)
    check(busy==0 and len(vehicles)==result["used"] and len(tickets)==n
          and sum(t["status"]==1 for t in tickets)==result["served"]==sum(len(v["ids"]) for v in vehicles)
          and sum(t["price"] for t in tickets)==sum(v["purchase"] for v in vehicles),"closing check")
    total=summarize(tickets,["qty","grams","cube","netInput","grossInput","net","gross","paidS","transfer","packing",
                              "readyWait","preWait","postWait","price"])
    paid=summarize(vehicles,["extra","labor","vehicleWait","inc","topup","fullFee","minBase","minOther"])
    check(total["paidS"]==finance["laborFen"],"labor mismatch")
    states={}
    for label,is_sent in (("shipped",True),("remaining",False)):
        rows=[t for t in tickets if (t["status"]==1)==is_sent]
        states[label]=dict(n=len(rows),**summarize(rows,["qty","grams","cube","netInput","grossInput"]))
    check(all(states["shipped"][k]+states["remaining"][k]==total[k] for k in ("qty","grams","cube","netInput","grossInput")),
          "quantity balance")
    counted=finance["rosterFen"]+total["transfer"]+total["packing"]+total["readyWait"]
    fixed=counted+total["preWait"]+total["postWait"]
    upfront=total["net"]-fixed
    balance=upfront-total["price"]
    bill=None if exclusive else dict(fixed=fixed,noExtraWait=counted,oldScope=total["net"]-counted-total["price"],
        net=balance,gross=balance+total["gross"]-total["net"],salary=finance["rosterFen"],fullRoster=finance["allRolesFen"],
        directOnly=balance+finance["rosterFen"]-total["paidS"],fullStaffNet=balance+finance["rosterFen"]-finance["allRolesFen"],
        reserved=reserved,reservedNet=upfront-reserved,netProtected=balance-paid["topup"],
        beforeTransfer=upfront,combined=upfront-paid["extra"],newTruck=upfront-paid["extra"]-paid["fullFee"],
        newTruckTarget=upfront-paid["extra"]-paid["fullFee"]-GOAL*len(vehicles),
        noSettlement=-fixed-total["price"],actualProfit=None)
    check(exclusive or balance+paid["inc"]==bill["combined"],"inter-company payments did not cancel")
    coverage=result["served"]==n
    status=dict(id=key,n=n,used=len(vehicles),offered=len(offers),empty=len(offers)-len(vehicles),
        sent=result["served"],left=result["unserved"],byReason=dict(by_reason),flow=states,
        maxOffers=max(peaks.values(),default=0),peakUsedWave=max(used_peak.values(),default=0),loadTeams=peak,
        contemporaneousWork="outside warehouse",blocks=sum(i>=0 for i in result["blocks"]),binding=dict(used_blocks),
        arrival48=sum(v<=DEADLINE for v in timebank["intakeToExit"]),
        scan48=sum(v<=DEADLINE for v in timebank["outbound"]),proxy48=sum(v<=DEADLINE for v in timebank["scanToProxy"]),
        proxyMissing=result["served"]-len(timebank["road"]),timing={k:dist(v) for k,v in sorted(timebank.items())},
        total=total,pay=paid,unusedNewTruckCost=unused_fee,account=bill,
        incrementalLoss=sum(v["inc"]<0 for v in vehicles),goalBoth=sum(bool(v["goalBoth"]) for v in vehicles) if observed else None,
        feeWeakSpot=min((v["inc"] for v in vehicles),default=None),approvedGeometry=0,
        observedCoordinates=None,syntheticFixedBuses=len(docs),unverifiedRevenue=total["net"],actualReceipt=None,
        gates=dict(fullCoverage=coverage,onTime=coverage and all(v<=DEADLINE for v in timebank["outbound"]),
          ownTrips=0,ownGoal=None,otherOperatorGoal=None,buyerPositive=(balance>0) if not exclusive else None,
          protectedBuyerPositive=(balance>paid["topup"]) if not exclusive else None,confirmedProfit=None,
          jointBusiness="NO_GO",optimization=False))
    return status,tickets,vehicles,docs,[dict(dim=k[0],value=k[1],**c) for k,c in sorted(group.items())]

def max_deadline(ctx,arm):
    return ctx["expiry"][arm]
