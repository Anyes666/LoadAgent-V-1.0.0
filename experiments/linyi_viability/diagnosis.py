"""Conditional add-on economics, duty windows and breakpoints. Amounts in fen."""
from collections import defaultdict
from experiments.linyi_own.terms import room
from .archive import check
from .release import exact

DAY=86400
MIN=300000
POSTED=("transfer","packing","preWait","readyWait","postWait","price")
TRUCK=("fee","residual","baseWait","vehicleWait","unloadLabor","stopWait")


def positive_limit(gain,n):
    """Strict profit at equality is not an improvement."""
    if n<=0 or gain<=0:
        return None
    return (gain-1)//n


def trigger(v,basis):
    when=v["day"]*DAY+basis
    check(when==v["call"] and v["baseScanProxy"]==when-basis,"zero time")
    amount=v["baseTickets"]*((200*basis+3599)//3600)
    cushion=v["ownB"]-MIN
    check(cushion>=0 and v["A"]>=v["B"]>=v["ownB"] and v["onTime"],"trigger")
    max_wait=(cushion//v["baseTickets"])*3600//200
    return dict(day=v["day"]+1,at=basis,extraMidnight=amount,ifMidnight=v["ownB"]-amount,
                passMidnight=cushion>=amount,slack=cushion,maxPriorWaitS=max_wait,
                ifOneHour=v["ownB"]-200*v["baseTickets"],ifTwoHours=v["ownB"]-400*v["baseTickets"],
                maxFreight=v["fee"]+cushion,minBase=v["baseNet"]-cushion,
                A=v["A"],B=v["B"],Bdirect=v["ownB"],service=v["exit"]-v["call"],
                exit=v["exit"]-v["day"]*DAY,arrival=v["arrival"]-v["day"]*DAY)


def pathways(visits,rows,truck,offset,base_only=False):
    planned={r["day"]:r for r in rows if r["prepared"]}
    check(len(planned)==sum(r["prepared"] for r in rows),"second reservation")
    events=[]
    for v in visits:
        z=trigger(v,offset)
        base=v["day"]*DAY
        row=planned.pop(v["day"],None)
        attached=len(v["ids"])
        check(attached<=1 and v["cause"] in ("BASE_ONLY","ATTACHED","NO_READY","EXTRA_COST","F11_LATE")
              and (v["cause"]=="BASE_ONLY")==base_only,"dispatch")
        if row is None:
            check(not attached and v["cause"] in ("BASE_ONLY","NO_READY"),"missing declaration")
            cause="BASE_ONLY" if base_only else "NO_DECLARATION"
        else:
            check(not base_only and row["first"] and row["arrival"]<=v["call"],"invisible declaration")
            if v["cause"]=="NO_READY":
                check(not attached and row["ready"]>v["call"],"unexpected denial")
                cause="NOT_READY"
            else:
                check(row["ready"]<=v["call"],"not ready")
                cause=v["cause"]
            check((row["i"] in v["ids"])==(row["trip"]>=0)==bool(attached),"released ticket")
            z.update(arrived=row["arrival"]-base,scan=row["scan"]-base,ready=row["ready"]-base,
                     lead=v["call"]-row["ready"],release=row["exit"]-base,wait=row["call"]-row["ready"],
                     net=row["net"],packing=row["packing"],returnCharge=row["transfer"],
                     scanExit=row["exit"]-row["scan"],deadline=row["limit"]-base)
        space=room(v,truck)
        z.update(cause=cause,load=v["load"],fill=space["minFillBps"],spare=space["headroomMm"],
                 tail=space["usableTail"],needed=space["addOnSpan"],at95=space["stress"]["95"]["fitsNecessary"],
                 at98=space["stress"]["98"]["fitsNecessary"],payloadLeft=space["payloadLeftG"])
        events.append(z)
    check(not planned,"orphan booking")
    return events


def account(pair,events,matching,previous,buses,fees):
    focus=matching["focus"]
    by_id={t["i"]:t for t in focus}
    buses_by_key={b["bus"]:b for b in buses}
    refunds={}
    source=[]
    for x in matching["oldBusRemoval"]:
        check(len(x["ids"])==1,"need group disclosure for multi-ticket withdrawal")
        i,=x["ids"]
        row=previous[i]
        bus=buses_by_key[row["bus"]]
        check(row["i"] in bus["ids"],"old service identity")
        refunded=exact((bus["purchase"],bus["extra"],len(bus["ids"])),[(row["price"],2*row["work"])])
        check(refunded==x["oldPaid"]-x["newPaid"]==row["price"]+x["savedTopup"],"refund")
        refunds[i]=refunded
    for v,e in zip(matching["visits"],events,strict=True):
        check(e["day"]==v["day"]+1,"day attribution")
        if not v["ids"]:
            continue
        i,=v["ids"]
        q=by_id[i]
        b=previous[i]
        check(q["net"]==b["net"]==fees[b["base"]]["净运费"],"fee lineage")
        source.append(dict(day=e["day"],base=b["base"],line=fees[b["base"]]["结算干线费"],
                           onward=fees[b["base"]]["结算外转费"],amount=b["net"],price=b["price"]))
        top=refunds[i]-b["price"]
        e.update(before=q["before"],shift=q["shiftS"],freed=refunds[i],ticket=v["onTicket"],
                 extraTrip=-v["truckDelta"],frozen=v["fixedRoster"]+top,direct=v["direct"]+top,
                 frozenNonrefundable=v["fixedRoster"]-b["price"],returnTopup=top)
    n=len(focus)
    check(n==len(refunds)==len(source),"focus partition")
    if not n:
        return dict(feeCap=None,priorTerms=None),source
    fixed=pair["fixed"]
    check(sum(e.get("frozen",0) for e in events)==fixed["noRebatch"] and
          sum(e.get("frozenNonrefundable",0) for e in events)==fixed["nonRefundable"] and
          sum(e.get("direct",0) for e in events)==fixed["perSecond"],"frozen manifest")
    savings=sum(refunds.values())
    no_delta=fixed["nonRefundable"]
    min_return=max(0,1-no_delta)
    # New charge applies only to own attachments. No monetary shock is replayed.
    cap=positive_limit(pair["gain"],n)
    return dict(
        feeCap=cap,feeCapDirect=positive_limit(pair["directLaborGain"],n),
        feeCapFrozen=positive_limit(fixed["noRebatch"],n),
        feeCapFrozenDirect=positive_limit(fixed["perSecond"],n),
        feeCapEachVisit=min((e["frozen"] for e in events if "frozen" in e))-1
            if all(e["frozen"]>0 for e in events if "frozen" in e) else None,
        unchangedNoTransfer=fixed["noRebatch"]-pair["ownItems"]["transfer"],
        fullNoTransfer=pair["gain"]-pair["ownItems"]["transfer"],
        saved=savings,minimumRefund=min_return,minimumRefundBps=None if not savings else
            (min_return*10000+savings-1)//savings,
        scoreHeadroom=min(e["slack"] for e in events if "frozen" in e),
        maxExtraFeeBoth=None if cap is None else min(cap,min(e["slack"] for e in events if "frozen" in e)),
        netOnBoard=sum(e["net"] for e in events if "frozen" in e),recordedLine=sum(e["line"] for e in source
            if e["line"] is not None),lineCount=sum(e["line"] is not None for e in source),
        recordedOnwardCount=sum(e["onward"] is not None for e in source),
        later=sum(q["shiftS"]>0 for q in focus),earlier=sum(q["shiftS"]<0 for q in focus),
        timeShift=sum(q["shiftS"] for q in focus),minShift=min(q["shiftS"] for q in focus),
        maxShift=max(q["shiftS"] for q in focus),held=sum(q["waitS"] for q in focus),
        days=[q["day"]+1 for q in focus],unique=len(set(q["base"] for q in focus))),source


def period(rows,buses,visits,days):
    """Event accounting month, by order arrival / base duty day / carrier cutoff. No attribution to causes."""
    nb=(days+6)//7
    data=[dict(block=j+1,local=0,truck=0,topup=0,used=0,late=0,n=0,attached=0) for j in range(nb)]
    for r in rows:
        x=data[r["day"]//7]
        x["n"]+=1
        x["local"]+=sum(r[a] for a in POSTED)
        x["late"]+=r["late"]
        x["attached"]+=r["trip"]>=0
    for v in visits:
        data[v["day"]//7]["truck"]+=sum(v[a] for a in TRUCK)
    for b in buses:
        x=data[min(nb-1,b["cut"]//(7*DAY))]
        x["topup"]+=b["topup"]
        x["used"]+=1
    return data


def compare(a,b,pair):
    rows=[]
    for x,y in zip(a,b,strict=True):
        check(x["block"]==y["block"] and x["n"]==y["n"],"different arrival cohorts")
        row=dict(block=x["block"],attached=y["attached"],n=y["n"],deltaBuses=y["used"]-x["used"])
        row.update({k:x[k]-y[k] for k in ("local","truck","topup")})
        row["signed"]=sum(row[k] for k in ("local","truck","topup"))
        rows.append(row)
    check(sum(z["signed"] for z in rows)+pair["components"]["salary"]==pair["gain"],"cohort costs")
    return rows
