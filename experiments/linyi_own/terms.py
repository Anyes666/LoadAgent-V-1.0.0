"""Recorded authority, uncertain costs, usable space and payment thresholds.

Monetary sensitivities keep every manifested load fixed. Failure is a breakpoint,
not a forecast of deferral, rejection, loading, rebooking or extra revenue.
"""
from math import prod
from collections import Counter
from .archive import Run, check, read, dump
from .cohort import SOURCE, AUDITS, cohorts, SEALED
from .register import DESIGN as D
from .witness import fee


def up(a,b):
    return (a+b-1)//b


def room(v,vehicle):
    u,*cargo=v["geometry"]["units"]
    length=vehicle["mm"][0]
    section=prod(u["mm"][1:])
    span=sum(50+x["mm"][0] for x in cargo)
    avail=length-300-span
    check(avail>0 and u["owner"]=="BASE" and u["xyz"][0]==length-150-u["mm"][0],
          "formula only applies to a preload adjacent to the front end")
    maxvol=avail*section
    raw=v["baseRawV"]
    check(maxvol>=raw and u["mm"][0]==up(raw,section),"inconsistent occupied extent")
    ok_load=v["mass"]<=vehicle["payload_g"]
    tests={str(p):dict(effectiveMm=up(100*raw,p*section),
              fitsNecessary=100*raw<=p*maxvol) for p in (100,98,95,90)}
    return dict(width=u["mm"][1],height=u["mm"][2],length=u["mm"][0],usableTail=v["tailMm"],
                addOnSpan=span,headroomMm=avail-u["mm"][0],maxExtraBulkMm3=maxvol-raw,
                minFillBps=up(raw*10000,maxvol),payloadLeftG=vehicle["payload_g"]-v["mass"],
                weightOK=ok_load,stress=tests,realShape=None,observedPosition=None)


def risk(v,contract,hired):
    check(v["ownB"]==v["A"]-v["residual"]-v["extra"] and v["fee"]==contract["cost_fen"],"car account")
    cushion=v["ownB"]-300000
    check(cushion>=0,"unapproved batch")
    shocks={}
    for bps in D["priceShocksBps"]:
        shocks[f"fee{bps}"]=up(v["fee"]*bps,10000)
    for bps in D["deductionShocksBps"]:
        shocks[f"sales{bps}"]=up(v["baseNet"]*bps,10000)
    for h in D["stressHours"]:
        shocks[f"prior{h}h"]=fee(h*3600)*v["baseTickets"]
    shocks.update(hiredPrice=hired["cost_fen"]-v["fee"],priorUnloading=2*v["baseWork"]+fee(v["baseWork"],6000))
    return dict(ref=v["ref"],day=v["day"],call=v["call"],A=v["A"],B=v["B"],residual=v["residual"],
        ownB=v["ownB"],remaining=cushion,peakFee=v["fee"]+cushion,requiredBase=v["baseNet"]-cushion,
        priceRiseBps=10000*cushion//v["fee"],salesLossBps=10000*cushion//v["baseNet"],
        maxSeparatePriorSeconds=(cushion//v["baseTickets"])*3600//200,
        risk={k:dict(additional=c,ownB=v["ownB"]-c,passDual=c<=cushion) for k,c in shocks.items()},
        geometry=room(v,contract),ids=v["ids"])


def service(rows,buses,loads,record,d):
    # C4-E already pays the increment floor. Here 'zero' means no prior *net*
    # contribution after the line haul has been paid, not a new truck.
    prior=sum(max(0,300000-max(0,v["inc"])) for v in buses)
    fresh=sum(max(0,300000+v["fullFee"]-max(0,v["inc"])) for v in buses)
    check(prior==record["finance"]["priorRequired"] and fresh>=prior,"prior stress")
    money=record["finance"]["profit"]
    h=d*86400
    onRoad=[r for r in rows if r["exit"]<h<=r["etaProxy"]]
    missing=[r for r in rows if r["exit"]>=h]
    distribution={str(k):sum(r["etaProxy"]-r["scan"]<=k*3600 for r in rows) for k in (48,72,96,120)}
    scan_after=sum(r["scan"]>=h for r in rows)
    end=max([h]+[v["free"] for v in loads])
    sales=record["finance"]["local"]["net"]
    earliest=max(0,up((sales-money+1)*10000,sales))
    return dict(priorZeroGap=prior,newTruckGap=fresh,needOriginal=sum(v["requiredPrior"]>0 for v in buses),
        ifNoPriorNet=money-prior,ifNewTruck=money-fresh,
        maxExtraFeesFen=money-1 if money>0 else None,minCollectionForPositiveBps=earliest,
        maxAdditionalPerOrderFen=(money-1)//len(rows) if money>0 else None,
        unsettled=missing_count(missing),inTransit=missing_count(onRoad),pendingScan=scan_after,
        endAt=record["lastExit"],tokensFreedBy=end,pointProxyWithinH=distribution,
        receipted=None,separatelyVerified=0)


def missing_count(rows):
    return dict(n=len(rows),net=sum(r["net"] for r in rows))


def pressure(loads,rows,vehicles,record,service_info):
    scenarios=[risk(v,vehicles[D["ownTruck"]],vehicles[D["alternativeTruck"]]) for v in loads]
    if not scenarios:
        return None
    report={}
    check(service_info["ifNoPriorNet"]==record["finance"]["ifZeroPrior"],"liability")
    for k in scenarios[0]["risk"]:
        inputs=[z["risk"][k] for z in scenarios]
        extra=sum(st["additional"] for st in inputs)
        report[k]=dict(passCount=sum(x["passDual"] for x in inputs),minChargeB=min(x["ownB"] for x in inputs),
                       extra=extra,shadowRemaining=record["finance"]["profit"]-extra)
    tests={str(k):sum(r["geometry"]["stress"][str(k)]["fitsNecessary"] for r in scenarios)
           for k in (100,98,95,90)}
    return dict(n=len(loads),support=len({v["ref"] for v in loads}),localSupport=len({rows[i]["base"] for v in loads for i in v["ids"]}),
                additionalHeadroom=min(v["remaining"] for v in scenarios),
                upperFee=min(v["peakFee"] for v in scenarios),minimumRevenue=max(v["requiredBase"] for v in scenarios),
                maxWaitS=min(v["maxSeparatePriorSeconds"] for v in scenarios),
                minFillBps=max(v["geometry"]["minFillBps"] for v in scenarios),
                requiredNetBps=10000-min(v["salesLossBps"] for v in scenarios),priceRiseBps=min(v["priceRiseBps"] for v in scenarios),
                fits=tests,price=report,private=scenarios)


def source_audit(r):
    prior=read(r.sealed("evidence/evidence.json"))
    offers=read(r.sealed("data/anchors.json"))
    evidence=read(r.get(SEALED["inputs"],"quotes.json","inputs"))
    byref={q["ref"]:q for q in evidence}
    check(len(offers)==len(byref)==14 and prior["actual_contracts"] is None and prior["same_origin"] is None,
          "ownership evidence changed")
    kinds=Counter()
    eligible=[]
    for b in offers:
        q=byref[b["ref"]]
        check(q["historicFlags"]==b["issues"] and b["saleable_verified"] is None,"ownership mismatch")
        reasons=q["sections"]["basic"]["reasons"]
        if b["contract"] is not True or not b["stop"]:
            kinds["unproven"]+=1
        elif reasons:
            kinds["+".join(reasons)]+=1
        else:
            kinds["optional"]+=1
            eligible.append(b)
    check(len(eligible)==1,"base sample change")
    contracts=[v for v in offers if v["contract"] is True and v["stop"]]
    retained=set(b["ref"] for b in eligible)
    declined=[b for b in contracts if b["ref"] not in retained]
    exact=[v for v in contracts if not v["issues"]]
    def group(items):
        return dict(batches=len(items),tickets=sum(v["tickets"] for v in items),
            net=sum(v["net"] for v in items),massG=sum(v["grams"] for v in items),volume=sum(v["mm3"] for v in items))
    return dict(source=prior,kinds=kinds,total=group(offers),mandatory=group(contracts),accepted=group(eligible),
           unserved=group(declined),exact=group(exact),
           exactDoublePass=sum(min(b["margin"],b["net"]-b["fee"])>=300000 for b in exact),
           approved=0,authority=False,feeEvidence=None,impairment=eligible[0]["issues"])


def consistency(r,d,ss):
    key=SEALED["native"][D["days"].index(d)]
    path=read(r.get(key,"engine.json"))["run"]
    data=read(r.get(key,path+"/result.json"))
    # BASE (basic) vs WBASE (room) isolates price-neutral allocation of the same first lot.
    check(data["EXT"]["events"]==data["BOOK"]["events"]==data["BASE"]["events"]==data["WBASE"]["events"]
          and data["BOOK"]["trips"]==data["BASE"]["trips"],"pure control has a local effect")
    x,y=data["BASE"]["trips"][0],data["WBASE"]["trips"][0]
    check([k for k in x if x[k]!=y[k]]==["cube"],"different first lot")
    check(ss["BASE"]["finance"]==ss["BOOK"]["finance"],"prebook mismatch")
    if d<=7:
        check(ss["BASE"]["finance"]==ss["WBASE"]["finance"] and data["ROOM"]==data["WROOM"],
              "single-lot replicate is distinct")
    return dict(firstLotOnlyVolumeVaries=True,noLocalClockDifference=True,duplicatedWeekly=d<=7)


def run():
    with Run("terms","terms",SOURCE+["terms.py"],design=D) as r:
        vehicles={t["code"]:t for t in read(r.sealed("data/CONT_vehicles.json"))["templates"]}
        info=source_audit(r)
        proof={}
        for d,ss in cohorts(r).items():
            tag=AUDITS[d]
            r.note(f"{d} d contractual support and fixed-manifest breakpoints")
            traced=consistency(r,d,ss)
            scenarios={}
            for k,record in ss.items():
                def get(folder):
                    return read(r.get(tag,folder+"/"+k+".json","audit"))
                rows,loads=get("tickets"),get("own")
                service_info=service(rows,get("carrier"),loads,record,d)
                p=pressure(loads,rows,vehicles,record,service_info)
                if p:
                    dump(r.private/f"exposure/{d}_{k}.json",p.pop("private"),True)
                scenarios[k]=dict(service=service_info,own=p)
                del rows
            proof[d]=dict(consistency=traced,cases=scenarios)
        dump(r.out/"terms.json",dict(eligibility=info,windows=proof,principal="PARTIAL_MODEL_ONLY",
             authorized=False,externalSafety=None,realProfit=None))


if __name__=="__main__":
    run()
