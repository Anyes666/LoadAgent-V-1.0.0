"""Replay declarations, deadline, rejection, vehicle ledger and fixed positions independently."""
from collections import defaultdict
from .archive import check
from .register import DESIGN
from . import space
from experiments.linyi_modes.layout import eligible

DAY=86400


def fee(secs,rate=200):
    check(type(secs) is int and secs>=0,"negative fee horizon")
    return -(-secs*rate//3600)


def statement(t,base,ids,rows,call,load,road):
    arrival=call+t["response_s"]
    dock=arrival+45
    service=415+load
    finish=dock+service
    # The two local staff posts are already on the payroll. Service on the receiving
    # side is incremental. Only the trip screen charges both as directly attributable.
    delta=dict(residual=base["net"]-base["fee"]-base["margin"],
               baseWait=base["tickets"]*fee(finish-call),vehicleWait=fee(dock-arrival,6000),
               dockLabor=2*service,unloadLabor=2*service,stopWait=fee(service,6000))
    goods=0
    for i in ids:
        x=rows[i]
        goods+=x["paidS"]+x["packing"]+x["preWait"]+fee(call-x["ready"])+fee(finish-call)
    a=base["net"]+sum(rows[i]["net"] for i in ids)-t["cost_fen"]
    b=base["margin"]+base["fee"]-t["cost_fen"]+sum(rows[i]["net"] for i in ids)
    check(a-b==delta["residual"]>=0,"gross bridge")
    extra=sum(delta.values())-delta["residual"]+goods
    base_work=60*base["tickets"]+40*base["pieces"]
    occupancy=base_work+service
    deadline=call-100800+172800
    daysafe=(finish<=deadline and all(finish<=rows[i]["limit"] for i in ids))
    pass_both=min(a,b,b-extra)>=300000
    return dict(**delta,localDirect=goods,terminalS=occupancy,baseWork=base_work,
        baseScanProxy=call-100800,baseLimitProxy=deadline,baseTickets=base["tickets"],baseNet=base["net"],
        baseGross=base["gross"],baseRawG=base["grams"],baseRawV=base["mm3"],originalFee=base["fee"],
        originalMargin=base["margin"],fee=t["cost_fen"],A=a,B=b,extra=extra,ownB=b-extra,
        grossUpper=base["gross"]+sum(rows[i]["gross"] for i in ids)-t["cost_fen"],onTime=daysafe,
        passes=pass_both,arrival=arrival,gate=arrival,dock=dock,exit=finish,
        road=road,eta=finish+road,complete=finish+road+occupancy,
        free=finish+max(t["turn_s"],2*road+occupancy))


def audit(ctx,arm,out,rows,clock):
    truck=ctx["truck"]
    profiles=ctx["profiles"]
    bases=ctx["anchors"]
    dims=DESIGN["sections"][arm["section"]]
    shape={}
    counts=defaultdict(list)
    meetings=defaultdict(list)
    reserved=set()
    proposed=[]
    # Reconstruct the candidate set from raw declarations, not the model's list of offers.
    if arm["frequency"] in ("once","week"):
        for b in sorted(bases.values(),key=lambda x:(x["second"],x["ref"])):
            if not b["stop"] or b["contract"] is not True:
                continue
            g=space.audit(truck,b,[],*dims)
            s=statement(truck,b,[],[],100800,0,ctx["road"][b["stop"]]["seconds"])
            if g["ok"] and s["passes"] and s["onTime"]:
                proposed.append(b)
                shape[b["stop"]]=b
    check([b["ref"] for b in proposed]==[x["ref"] for x in arm["offers"]],"admission discrepancy")
    active=set(arm["activeDays"])
    choice=[]
    for i,((ar,j),x) in enumerate(zip(ctx["stream"],rows,strict=True)):
        day=ar//DAY
        p=profiles[j%len(profiles)]
        if day not in active or j>=len(profiles) or not eligible(p):
            continue
        key=(day,p["stop"])
        if arm["route"]=="none" or (arm["route"]!="local" and key[1] not in shape):
            continue
        if arm["route"]=="book":
            if key in reserved or not space.audit(truck,shape[key[1]],[(i,p)],*dims)["ok"]:
                continue
            reserved.add(key)
        choice.append(i)
        call=(day+1)*DAY+14400
        counts[key].append(i)
        if x["ready"]<=call:
            meetings[key].append(i)
            check(x["call"]>=call,"premature rebooking")
        else:
            check(x["trip"]==-1,"late preparation assigned")
    check(arm["selected"]==choice,"wrong preparation list")
    expected=[]
    runs=[]
    openings=[0]*truck["quantity"]
    for day in sorted(active):
        call=(day+1)*DAY+14400
        check(call in clock,"no evaluation tick")
        if arm["route"]=="local":
            for (d,stop),ids in sorted(meetings.items()):
                if d!=day:
                    continue
                upper=sum(max(0,rows[i]["net"]) for i in ids)
                check(upper<truck["cost_fen"]+300000,"upper contradicted")
                expected.append(dict(call=call,stop=stop,n=len(ids),upper=upper,reason="BELOW_FREIGHT_FLOOR"))
        for b in proposed:
            stop=b["stop"]
            road=ctx["road"][stop]["seconds"]
            candidates=meetings[day,stop]
            token=next((j for j,v in enumerate(openings) if v<=call),None)
            lines=[]
            record=dict(call=call,stop=stop,n=len(candidates),ref=b["ref"],taken=0)
            expected.append(record)
            if token is None:
                record.update(reason="NO_TRUCK")
                continue
            geo=space.audit(truck,b,[],*dims)
            reason="NO_READY" if arm["attach"] else "BASE_ONLY"
            if arm["attach"]:
                for i in candidates:
                    trial=lines+[(i,profiles[ctx["stream"][i][1]])]
                    test=space.audit(truck,b,trial,*dims)
                    if not test["ok"]:
                        reason="FIRST_UNFIT"
                        break
                    geo=test
                    lines=trial
            ids=[v[0] for v in lines]
            costs=statement(truck,b,ids,rows,call,geo["loadS"],road)
            if ids and not (costs["passes"] and costs["onTime"]):
                reason="EXTRA_COST" if costs["onTime"] else "F11_LATE"
                ids=[]
                geo=space.audit(truck,b,[],*dims)
                costs=statement(truck,b,ids,rows,call,0,road)
            check(costs["passes"] and costs["onTime"] and geo["ok"],"vehicle approval")
            record.update(reason="ATTACHED" if ids else reason,taken=len(ids))
            current=out["trips"][len(runs)]
            openings[token]=costs["free"]
            checks=dict(ids=ids,token=token,call=call,stop=stop,ref=b["ref"],load=geo["loadS"],
                        mass=geo["massG"],cube=geo["cubeMm3"])
            check({**checks,**{k:costs[k] for k in current if k not in checks}}==current,"trip identity")
            check(all(current[k] in clock for k in ("call","arrival","gate","dock","exit")),"missing vehicle tick")
            check(all(rows[i]["trip"]==len(runs) and rows[i]["exit"]==current["exit"] for i in ids),"assigned cargo")
            runs.append(dict(**checks,**costs,geometry=geo,historicalIssues=b["issues"],actualAuthority=None,
                             tailMm=geo["units"][0]["xyz"][0]-150,section=arm["section"],
                             candidates=len(candidates),cause=record["reason"],day=day,
                             waitStock=0,vehicleQueue=costs["dock"]-costs["arrival"]))
    check(out["reviews"]==expected and len(runs)==len(out["trips"]),"review mismatch")
    return runs
