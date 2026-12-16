"""Cohort accounting, with one credit per F11 shipment and one per signed base lot."""
from collections import Counter
from experiments.linyi_calibration.flow import PEOPLE
from experiments.linyi_modes.inputs import unit_key
from experiments.linyi_modes.ledger import dist, prep_cost
from . import witness, sweep, external
from .archive import check, canonical
from .witness import fee

ORDER_COST=("transfer","packing","preWait","readyWait","postWait","price")
TRIP_COST=("fee","residual","baseWait","vehicleWait","unloadLabor","stopWait")


def sums(rows,fields):
    return {k:sum(x[k] for x in rows) for k in fields}


def rebook(ctx,arm,out,clock):
    pools=ctx["pools"]
    idx={p["key"]:i for i,p in enumerate(pools)}
    standard=next(p["cap"] for p in pools if p["key"].endswith("/N"))
    check(len(idx)==len(pools) and all(p["cap"]==standard for p in pools if p["key"].endswith("/N")),"pool keys")
    chosen=set(arm["selected"])
    rows=[]
    appointments=[]
    n=len(ctx["profiles"])
    for i,((ar,j),e) in enumerate(zip(ctx["stream"],out["events"],strict=True)):
        p=ctx["profiles"][j%n]
        order=ctx["orders"][i]
        ready,call,end,trip,slot,*starts=e
        path=arm["plans"][j] if i in chosen else ctx["plain"][j]
        jobs=path["jobs"]
        scan=starts[1]+8
        assigned=trip>=0
        check(p["id"]==order["base"] and ar==order["arrival_s"] and order["day"]==ar//86400 and
              scan<=ready<=call<=end and path["bulk"]==(i in chosen),"source event mismatch")
        paid=0
        for start,job in zip(starts,jobs,strict=True):
            if start<0:
                check(assigned and job["op"]=="HANDOFF","improper bypass")
                continue
            stop=start+job["seconds"]
            check(start in clock and stop in clock,"operation outside engine clock")
            paid+=job["seconds"]*sum(k in PEOPLE for k in job["roles"])
        check(end in clock and ar in clock,"arrival or service missing")
        book=p["packed"] if i in chosen else p["raw"]
        check(path["book"]==book,"manifest changed")
        pool=release=None
        work=0
        if not assigned:
            work=jobs[-1]["seconds"]
            release=call+work
            pool=idx[unit_key(p,book[1],book[0],standard)]
        travel=ctx["road"][p["stop"]]["seconds"]
        row=dict(i=i,order=order["id"],base=p["id"],day=order["day"],lane=p["lane"],point=p["stop"],
            channel=p["channel"],kind=p["kind"],risk=p["risk"],first=j<n,prepared=i in chosen,
            qty=p["pieces"],grams=p["weightG"],cube=p["declaredMm3"],book=book,arrival=ar,
            unload=starts[0],scan=scan,ready=ready,call=call,trip=trip,work=work,handover=release,
            cutoff=slot if not assigned else None,limit=scan+172800,exit=end,late=end>scan+172800,
            pool=pool,bus=None,price=0,loadStart=None,loadEnd=None,paidS=paid,roadProxyS=travel,
            etaProxy=end+travel,receipt=None,penalty=None,safetyCertified=False,
            net=p["netFreightFen"],gross=p["freightFen"],packing=prep_cost(p,ctx["eco"]) if i in chosen else 0,
            transfer=0 if assigned else 2000,preWait=fee(starts[0]-ar),readyWait=fee(call-ready),
            postWait=fee(end-(call if assigned else release)))
        rows.append(row)
        if not assigned:
            appointments.append(row)
    check(len(rows)==len({x["order"] for x in rows}),"duplicate credit")
    supply,buses,tickets=external.settle(appointments,pools,ctx["rate"])
    for ticket in tickets:
        rows[ticket["i"]].update(ticket)
    for b in buses:
        b["qty"]=sum(rows[i]["qty"] for i in b["ids"])
        b["gross"]=sum(rows[i]["gross"] for i in b["ids"])
    return rows,buses,supply


def account(ctx,arm,rows,supply,runs,resources):
    h=ctx["horizon"]
    local=sums(rows,("qty","grams","cube","net","gross","paidS",*ORDER_COST))
    base=sums(runs,("baseNet","baseGross","baseTickets","dockLabor",*TRIP_COST))
    last=max([h]+[r["exit"] if r["trip"]>=0 else r["handover"] for r in rows]+[v["exit"] for v in runs])
    shifts=-(-last//28800)
    labor=local["paidS"]+base["dockLabor"]
    salary=shifts*29*28800
    check(salary>=labor==sum(resources["roles"][k]["seconds"] for k in PEOPLE),"labor balance")
    check(local["price"]==supply["purchase"] and
          local["net"]==supply["net"]+sum(r["net"] for r in rows if r["trip"]>=0),"economic partition")
    costs=dict(**{k:local[k] for k in ORDER_COST},**{k:base[k] for k in TRIP_COST},
               salary=salary,topup=supply["topup"])
    net=local["net"]+base["baseNet"]
    gross=local["gross"]+base["baseGross"]
    cost=sum(costs.values())
    profit=net-cost
    # No actual penalty amount or unobserved owner payment has been imputed.
    finance=dict(local=local,base=base,shifts=shifts,lastLocal=last,directLabor=labor,
        costs=costs,revenue=net,cost=cost,profit=profit,grossUpper=gross-cost,
        directOnly=profit+salary-labor,priorRequired=supply["requiredPrior"],
        ifZeroPrior=profit-supply["requiredPrior"],actualProfit=None,penalty=None)
    return finance


def verify_reference(prior,old_b,rows,buses,account,old):
    for i,(p,x) in enumerate(zip(prior,rows,strict=True)):
        for k in ("i","base","order","day","arrival","unload","scan","limit","ready","call","exit","handover",
                  "cutoff","book","work","net","gross","paidS","packing","transfer","preWait","readyWait",
                  "postWait","price","loadStart","loadEnd","pool"):
            check(p[k]==x[k],f"prior C4-E field {i} {k}")
    def signatures(vehicles):
        return sorted((v["cut"],v["pool"],tuple(v["ids"]),v["purchase"],v["net"],v["extra"],v["topup"])
                      for v in vehicles)
    check(signatures(old_b)==signatures(buses),"C4-E manifests")
    check(account["profit"]==old["netProtected"]+old["salary"]-old["fullRoster"] and
          account["costs"]["salary"]==old["fullRoster"],"C4-E full staff comparator")


def ledger(ctx,arm,out,ticks):
    clock=set(ticks)
    check(len(clock)==len(ticks) and ticks[0]==0 and ticks==sorted(ticks),"unreliable clock")
    resources=sweep.audit(ctx,arm,out)
    rows,buses,supply=rebook(ctx,arm,out,clock)
    runs=witness.audit(ctx,arm,out,rows,clock)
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
