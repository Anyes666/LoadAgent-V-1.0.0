"""Same obligations, same five local orders. Conditional business comparison, no dispatch."""
from .cash import wait
from .physical import need,prepare,evaluate,positions,box_attrs,carton
from .layouts import lines_for
from .witness import audit


def ceil(a,b):
    return (a+b-1)//b


def preload(t,truck,pct):
    need(type(pct) is int and 0<pct<=100 and t["baseRawV"]>0,"section inputs")
    length,width,height=truck["mm"]
    dx=ceil(100*t["baseRawV"],2300*2800*pct)
    x=min(length-150-dx,(8*length-5*dx)//10)
    return dict(key="PRELOAD",owner="BASE",stop=1,mm=[dx,2300,2800],xyz=[x,(width-2300)//2,0],
                grams=t["baseRawG"],lift_mm=0,cg2=[dx,2300])


def examined(lines,mode,truck,stock=None):
    units=prepare(lines,mode)
    geom,cols=evaluate(units,mode,truck,stock)
    log=positions(cols) if geom["code"]=="OK" else []
    if log:
        need(audit(lines,mode,truck,geom,log,stock)==sum(p["pieces"] for i,p,r in lines),"audit mismatch")
    return dict(mm=truck["mm"][0],geom=geom,positions=log,preload=stock)


def alternative(fullTicket,refund,local,fee,service,direct,paid):
    """Company payroll frozen. Dock work measured only in the direct-labor sensitivity."""
    need(all(type(x) is int for x in (fullTicket,refund,local,fee,service,direct,paid)) and
         min(refund,local,fee,direct)>=0 and service>415,"dedicated inputs")
    wait_gate=wait(45,6000)
    wait_stop=wait(service,6000)
    out=fee+wait_gate+wait_stop+2*service
    full=fullTicket-out
    return dict(fee=fee,gate=wait_gate,stop=wait_stop,destinationLabor=2*service,
                full=full,noRefund=full-refund,directDelta=full-2*service-paid,
                AFen=local-fee,BFen=None,afterWorkFen=local-out-direct-2*service,
                sameRefundStrictFee=fee+full-1 if fee+full>0 else None,actualDispatch=False)


def same_ticket(t,solo,f,event,removal,receipt):
    day=t["day"]+1
    ids=[f["i"]]
    need(day==receipt["day"]==f["day"]+1==solo["day"]+1==event["day"]+1 and
         ids==t["ids"]==event["ids"]==removal["ids"] and solo["ids"]==[] and
         f["point"]==solo["stop"]==t["stop"] and f["call"]==t["call"]==solo["call"]==event["call"] and
         t["baseTickets"]==solo["baseTickets"]==38 and t["baseNet"]==solo["baseNet"]==1200000 and
         t["fee"]==solo["fee"] and t["residual"]==solo["residual"],"responsibility")
    service=t["load"]+415
    need(f["arrival"]<=f["scan"]<=f["ready"]<=f["call"]<f["loadStart"]==solo["exit"] and
         f["call"]+1845+service==t["exit"]==f["exit"]==f["loadEnd"]<=min(f["scan"]+172800,t["baseLimitProxy"])
         and t["load"]==event["delayed"]==t["exit"]-solo["exit"],"visit clock")
    refund=removal["oldPaid"]-removal["newPaid"]
    full=sum(f["gains"].values())+removal["savedTopup"]
    more={k:t[k]-solo[k] for k in ("baseWait","vehicleWait","unloadLabor","stopWait")}
    delta=full-sum(more.values())
    need(all(x>=0 for x in more.values()) and sum(more.values())==-event["truckDelta"] and
         refund==f["gains"]["price"]+removal["savedTopup"]==receipt["refundFen"] and
         sum(f["gains"].values())==event["onTicket"]==f["onTicket"] and
         delta==receipt["frozenRefundFen"]==event["fixedRoster"] and
         delta-refund==receipt["frozenNoRefundFen"] and
         delta-f["paidDelta"]-2*t["load"]==event["direct"]==receipt["frozenDirectFen"],"increment")
    return dict(day=day,net=f["net"],service=service,call=f["call"],exit=f["exit"],scan=f["scan"],
                localSlack=f["scan"]+172800-f["exit"],baseSlack=t["baseLimitProxy"]-t["exit"],
                ticket=full,refund=refund,extra=more,combined=delta,combinedZero=delta-refund,
                localPrice=f["gains"]["price"],withoutRefundStrictFee=None if delta<=refund else delta-refund-1,
                pooledStrictFee=None if delta<=0 else delta-1,minimumRefund=max(0,refund-delta+1),slotDelta=0,
                truckA=t["A"],truckBProxy=t["B"],workProxy=t["ownB"],truckBObserved=None,
                baseWorkProxy=solo["ownB"],realChangeAuthority=None)


def purchases(spec,ps,model,records,trucks,prior,zero,two,matched):
    need(len(two)==5 and len(trucks)==5 and trucks[-1]["mm"][0]==17500,"template count")
    hits={}
    visits=[]
    geometry=[]
    separate=[]
    actual=set()
    for t,solo,f,event,b,receipt in zip(two,zero,matched["focus"],matched["visits"],matched["oldBusRemoval"],
                                         prior["n2"],strict=True):
        v=same_ticket(t,solo,f,event,b,receipt)
        visits.append(v)
        lines=lines_for(t["ids"],ps,model,records)
        i,p,r=lines[0]
        need(f["net"]==p["netFreightFen"] and f["qty"]==p["pieces"] and f["book"]==p["packed"],"ticket")
        actual.add(model["stream"][i][1])
        for mode in spec["scenarios"]:
            k=mode["code"]
            bare=carton(r["gate"],mode["box"])
            material=-f["gains"]["packing"]-box_attrs(p,r,mode["box"])[2]
            need(material==(-f["gains"]["packing"] if bare else 0),"sleeve")
            if k=="S":
                fleet=[]
                for truck in trucks:
                    q=examined(lines,mode,truck)
                    need(q["geom"]["seconds"]==t["load"] and truck["response_s"]==1800,"service")
                    money=alternative(v["ticket"],v["refund"],v["net"],truck["cost_fen"],v["service"],
                                      t["localDirect"],f["paidDelta"])
                    fleet.append(dict(**q,finance=money if q["positions"] else None))
                separate.append(dict(day=v["day"],fleet=fleet))
            hits.setdefault(k,{})
            for percent in spec["finance"]["anchorFillPercent"]:
                truck=trucks[-1]
                block=preload(t,truck,percent)
                q=examined(lines,mode,truck,block)
                ok=bool(q["positions"])
                need(q["geom"]["seconds"]==t["load"],"service altered")
                spare=block["xyz"][0]-200-q["geom"]["depth"]
                # Necessary from axial space alone. The original section is treated as one opaque block.
                extent=truck["mm"][0]-350-q["geom"]["depth"]
                required=ceil(t["baseRawV"]*10000,extent*2300*2800) if extent>0 else None
                if k=="S" and percent==100:
                    base,*cargo=t["geometry"]["units"]
                    need(ok and block==base and spare==receipt["spareMm"] and required==receipt["requiredFillBps"]
                         and len(cargo)==len(q["positions"]) and all(
                            a["xyz"]+a["mm"]+[a["grams"]]==position[2:9] and
                            a["key"]==str(position[0])+"."+str(position[1])
                            for a,position in zip(cargo,q["positions"])),"preload identity")
                geometry.append(dict(day=v["day"],mode=k,fill=percent,spareMm=spare,minimumBps=required,
                                     frozen=v["combined"]+material if ok else None,**q))
                h=hits[k].setdefault(str(percent),dict(count=0,unusable=0,keptOnSlot=0,
                    frozenWithFallback=0,zeroWithFallback=0,material=0,alerts=0,minFillBps=0))
                h["minFillBps"]=max(h["minFillBps"],required)
                if ok:
                    h["count"]+=1
                    h["material"]+=material
                    h["frozenWithFallback"]+=v["combined"]+material
                    h["zeroWithFallback"]+=v["combinedZero"]+material
                    h["alerts"]+=int(sum(q["geom"]["pressure"][1:3])>0)
                else:
                    h["keptOnSlot"]+=1
                    h["unusable"]+=int(q["geom"]["code"] in ("BASE","CUBE","MASS","BASE_CG"))
    dedicated=[]
    for j,truck in enumerate(trucks):
        checks=[e["fleet"][j]["finance"] for e in separate]
        good=[c for c in checks if c is not None]
        dedicated.append(dict(mm=truck["mm"][0],eligible=len(good),full=sum(c["full"] for c in good),
                    zero=sum(c["noRefund"] for c in good),direct=sum(c["directDelta"] for c in good),
                    maxA=max((c["AFen"] for c in good),default=None),improved=sum(c["full"]>0 for c in good)))
    n0=prior["cases"]["N0"]
    n2=prior["cases"]["N2"]
    need(len(actual)==2 and sum(d["combined"] for d in visits)==hits["S"]["100"]["frozenWithFallback"]==
         n2["frozenRefundFen"] and sum(d["combinedZero"] for d in visits)==n2["frozenNoRefundFen"] and
         sum(v["net"] for v in visits)==25000,"matched five")
    return dict(visits=visits,extraTrucks=dedicated,byFill=hits,localTemplates=len(actual),
                fullChange=n2["gainFen"],slotProfit=n0["profitFen"],fullProfit=n2["profitFen"],
                mixEffect=n2["otherEffectsFen"],frozen=sum(d["combined"] for d in visits),
                zero=sum(d["combinedZero"] for d in visits),local=sum(v["net"] for v in visits),
                protected=n0["baseNetFen"],existingNet=n0["revenueFen"],scope="N0 matched / contribution in fen",
                authorized=None),dict(separate=separate,fill=geometry)
