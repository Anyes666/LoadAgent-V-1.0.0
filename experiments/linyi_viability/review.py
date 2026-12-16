"""Check the fixed H09 obligation against the native event trace.
The accounting schema below follows linyi_own/ledger.py. The two new clocks
use a separate physical and temporal witness with the frozen statement tariff.
"""
from collections import Counter
from experiments.linyi_modes.layout import eligible
from experiments.linyi_own import space,sweep,witness
from experiments.linyi_own.ledger import rebook,account,dist
from .archive import check,canonical
from .inputs import DAY,SPEC


def original(truck,batch,ids,rows,day,t,load,road):
    x=witness.statement(truck,batch,ids,rows,t,load,road)
    # Only the date anchor changes. Do not inherit the previous next-day
    # 04:00 offset when judging the same-day call against midnight.
    scan=day*DAY
    x.update(baseScanProxy=scan,baseLimitProxy=scan+2*DAY,
             onTime=x["exit"]<=scan+2*DAY and all(x["exit"]<=rows[i]["limit"] for i in ids))
    return x


def verify_vehicles(ctx,a,out,rows,clock):
    spec,=[t for t in SPEC["arms"] if t[0]==a["id"]]
    offset,scope=spec[2:]
    check((a["offsetS"],a["scope"])==(offset,scope) and a["attach"]==(scope!="none"),"scope")
    days=list(range(0,ctx["horizon"]//DAY,7))
    check(days==a["activeDays"] and len(out["trips"])==len(out["reviews"])==len(days),"calendar")
    base=ctx["anchors"]["H09"]
    truck=ctx["truck"]
    destination=base["stop"]
    road=ctx["road"][destination]["seconds"]
    check(a["section"]=="room" and a["offers"][0]["ref"]==base["ref"] and base["contract"] is True,
          "base identity")
    zero=space.audit(truck,base,[],2300,2800)
    check(zero["ok"],"preloaded block")
    pickups={}
    proofs={}
    if scope!="none":
        for i,x in enumerate(rows):
            day=x["day"]
            if day not in days or day in pickups or not x["first"] or x["point"]!=destination:
                continue
            ref=ctx["stream"][i][1]
            p=ctx["profiles"][ref]
            if not eligible(p) or x["arrival"]>day*DAY+offset:
                continue
            if scope=="origin" and ctx["labels"][ref]!=ctx["preloadOrigin"]:
                continue
            if ref not in proofs:
                proofs[ref]=space.audit(truck,base,[(i,p)],2300,2800)["ok"]
            if proofs[ref]:
                pickups[day]=i
    check(a["selected"]==sorted(pickups.values()),"noncausal or repeated reservation")
    ready_at=[0]*truck["quantity"]
    runs=[]
    for j,day in enumerate(days):
        call=day*DAY+offset
        check(call in clock,"missing review")
        token=next((k for k,t in enumerate(ready_at) if t<=call),None)
        check(token is not None,"obligation lacks truck")
        i=pickups.get(day)
        ids=[]
        geo=zero
        why="NO_READY" if a["attach"] else "BASE_ONLY"
        if i is not None:
            check(rows[i]["call"]>=call,"early release")
        ready=i is not None and rows[i]["ready"]<=call
        if ready:
            ids=[i]
            geo=space.audit(truck,base,[(i,ctx["profiles"][ctx["stream"][i][1]])],2300,2800)
        check(geo["ok"] and not geo["safetyCertified"],"conditional geometry")
        exp=original(truck,base,ids,rows,day,call,geo["loadS"],road)
        if ids and (not exp["passes"] or not exp["onTime"]):
            why="F11_LATE" if not exp["onTime"] else "EXTRA_COST"
            ids=[]
            geo=zero
            exp=original(truck,base,ids,rows,day,call,0,road)
        check(exp["onTime"] and exp["passes"],"base must still pass")
        if ids:
            why="ATTACHED"
        expected=dict(call=call,stop=destination,n=int(ready),ref=base["ref"],taken=len(ids),reason=why)
        check(out["reviews"][j]==expected,"review")
        fields=dict(ids=ids,token=token,call=call,stop=destination,ref=base["ref"],load=geo["loadS"],
                    mass=geo["massG"],cube=geo["cubeMm3"])
        trip=out["trips"][j]
        check(trip==dict(**fields,**{k:exp[k] for k in ("A","B","extra","ownB","arrival","gate","dock","exit","free")})
              and all(trip[k] in clock for k in ("arrival","gate","dock","exit")),"native charge or event")
        check(all(rows[q]["trip"]==j and rows[q]["exit"]==exp["exit"] for q in ids),"trip attribution")
        ready_at[token]=exp["free"]
        runs.append(dict(**fields,**exp,geometry=geo,historicalIssues=base["issues"],actualAuthority=None,
                 tailMm=geo["units"][0]["xyz"][0]-150,section="room",candidates=int(ready),cause=why,day=day,
                 waitStock=0,vehicleQueue=exp["dock"]-exp["arrival"]))
    return runs


def ledger(ctx,arm,out,ticks):
    clock=set(ticks)
    check(len(clock)==len(ticks) and ticks[0]==0 and ticks==sorted(ticks),"unreliable clock")
    resources=sweep.audit(ctx,arm,out)
    rows,buses,supply=rebook(ctx,arm,out,clock)
    runs=verify_vehicles(ctx,arm,out,rows,clock)
    for v in runs:
        first=v["dock"]+415
        for i in v["ids"]:
            x=rows[i]
            x["loadStart"]=first
            first+=ctx["templates"][ctx["stream"][i][1]]["load"]
            x["loadEnd"]=first
        check(first==v["exit"],"missing loading interval")
    members=[i for v in buses+runs for i in v["ids"]]
    check(sorted(members)==list(range(len(rows))) and resources["late"]==supply["late"],"service partition")
    check(resources["zones"]["EXTERNAL"]["peak"]==supply["peak"],"external inventory discrepancy")
    acc=account(ctx,arm,rows,supply,runs,resources)
    stats=dict(n=len(rows),own=out["own"],external=out["external"],prepared=len(arm["selected"]),
        back=len(arm["selected"])-out["own"],trips=len(runs),baseTickets=acc["base"]["baseTickets"],
        mixed=sum(bool(v["ids"]) for v in runs),passes=sum(v["passes"] for v in runs),
        dispatchRate=None if not runs else sum(v["passes"] for v in runs)/len(runs),
        allService=len(rows)+acc["base"]["baseTickets"],late=resources["late"],
        baseLate=sum(v["baseTickets"] for v in runs if not v["onTime"]),
        arrivalLate=sum(x["exit"]>x["arrival"]+172800 for x in rows),
        beforeEnd=sum(x["exit"]<ctx["horizon"] for x in rows),
        lastExit=resources["last"],onTime=resources["onTime"],operationCount=resources["operations"],
        reasons=Counter(v["reason"] for v in out["reviews"]),baseBatchHash=canonical(
            [[v[k] for k in ("ref","call","baseNet","baseTickets","fee")] for v in runs]),
        minB=min((v["ownB"] for v in runs),default=None),evidence="SIMULATION_ONLY")
    timing=dict(scanExit=dist([x["exit"]-x["scan"] for x in rows]),
                arrivalExit=dist([x["exit"]-x["arrival"] for x in rows]),
                pre=dist([x["unload"]-x["arrival"] for x in rows]),
                ready=dist([x["call"]-x["ready"] for x in rows]),
                after=dist([x["exit"]-(x["handover"] or x["call"]) for x in rows]),
                ownWait=dist([x["call"]-x["ready"] for x in rows if x["trip"]>=0]),
                truckWaitForGoods=dist([v["waitStock"] for v in runs]),
                gateToDock=dist([v["vehicleQueue"] for v in runs]),
                road=dist([x["roadProxyS"] for x in rows]),
                toPointProxy=dist([x["etaProxy"]-x["scan"] for x in rows]))
    return dict(**stats,finance=acc,supply=supply,timing=timing),resources,rows,buses,runs
