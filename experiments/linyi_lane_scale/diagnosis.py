"""Explain exposure, never impute control rights or an actual transport offer."""
from collections import Counter,defaultdict
from .archive import check
from .slotbook import _quote
from .mechanics import TARGET,ceil


def decomposition(book,price):
    q=book["quote"]["maximumRateFenPerBillableTonne"]
    n,d=price
    return [(q*d-n)*100,n]


def threshold(z,rate,bills):
    rev=z["revenueFen"]
    count=z["localTickets"]
    left=rev-z["slotFen"]
    after=left-z["topupFen"]
    handoff=after-z["transferFen"]
    end=handoff-z["waitingFen"]
    check(end==z["preSalaryContributionFen"],"slot bridge")
    offer=_quote(bills,rev-z["otherVariableFen"],*rate)
    max_per_ticket=after-z["waitingFen"]
    return dict(tickets=count,net=rev,list=z["slotFen"],topup=z["topupFen"],
        transfer=z["transferFen"],wait=z["waitingFen"],post=z["postWaitFen"],afterList=left,
        afterBuy=after,afterTransfer=handoff,contribution=end,
        noMinimum=end+z["topupFen"],noPost=end+z["postWaitFen"],
        noWait=handoff,noTransfer=max_per_ticket,
        afterOverlapIfAll=end+z["externalOverlapUpperFen"],
        breakEvenTransfer=max_per_ticket//count if max_per_ticket>=0 else None,
        equivalentMissingPerTicket=ceil(-end,count) if end<0 else 0,
        quote=offer["maximumRateFenPerBillableTonne"],
        balance=offer["netAtMaximumFen"],nextBalance=offer["netAtNextFen"])


def lanes(d,s):
    ext,buses=d["history/EXT"],d["history/buses"]
    accounts=defaultdict(Counter)
    bills=defaultdict(list)
    for bus in buses:
        rows=[ext[i] for i in bus["ids"]]
        lane=rows[0]["lane"]
        channel=rows[0]["channel"]
        check(all((r["lane"],r["channel"])==(lane,channel) for r in rows),"same service")
        weights=[max(3200*r["grams"],r["cube"]) for r in rows]
        bills[lane].append((weights,bus["extra"]))
        gross=sum(r["net"] for r in rows)
        hand=sum(r["transfer"] for r in rows)
        wait=sum(r["readyWait"]+r["preWait"]+r["postWait"] for r in rows)
        paid=bus["purchase"]+bus["topup"]
        accounts[lane,channel].update(dict(count=len(rows),net=gross,charge=sum(weights),buses=1,
                   detail=bus["purchase"],floor=bus["topup"],bill=paid,transfer=hand,wait=wait,
                   contribution=gross-paid-hand-wait))
    out={}
    parts=[]
    for loc,z in s["lane"].items():
        out[loc]=threshold(z,d["rate"],bills[loc])
        cut=out[loc]
        check(cut["balance"] is None or cut["balance"]>=0>cut["nextBalance"],"cent boundary")
        total=0
        for channel in ("STANDARD","EXPERT","ISO"):
            values=accounts[loc,channel]
            total+=values["contribution"]
            if values:
                parts.append(dict(lane=loc,channel=channel,**values))
        check(total==cut["contribution"],"service decomposition")
    return out,parts


def min_success(win,loss):
    if win is None or loss is None:
        return None
    if loss>0:
        return 0
    if win<=0:
        return None
    return 1+(-loss*10000)//(win-loss)


def realized(tries,wins,losses):
    """Outcomes of a fixed five-visit comparison. No probabilities assigned to patterns."""
    n=len(tries)
    check(n==5 and set(tries)==set(wins)==set(losses),"visits")
    if any(wins[k] is None or losses[k] is None for k in tries):
        return None
    by_failure=defaultdict(list)
    for pattern in range(1<<n):
        value=sum((losses if pattern>>i&1 else wins)[k] for i,k in enumerate(tries))
        by_failure[pattern.bit_count()].append(value)
    return [dict(failures=i,count=len(z),min=min(z),max=max(z),positive=sum(a>0 for a in z))
            for i,z in sorted(by_failure.items())]


def reserve(pub,details):
    ids=[v["day"] for v in details["visits"]]
    check(len(set(ids))==5 and all(q["arrivalS"]<=q["extScanS"]<=q["extCallS"]<q["extCutS"]
        <q["extExitS"]<q["callS"]<q["exitS"]<=q["limitS"] for q in details["visits"]),"preselect")
    result=[]
    for s in pub["grid"]:
        pct=s["refundPct"]
        lag=s["noticeLagS"]
        extra=s["extraEachEndS"]
        mode=s["mode"]
        win={r["day"]:r["gainFen"] for r in details["success"] if r["refundPct"]==pct
             and r["extraEachEndS"]==extra}
        loss={r["day"]:r["gainFen"] for r in details["failure"] if r["refundPct"]==pct
              and r["mode"]==mode and r["noticeLagS"]==lag}
        checked=realized(ids,win,loss)
        per=[min_success(win[k],loss[k]) for k in ids]
        each=None if None in per else max(per)
        p=min_success(s["successFen"],s["failureFen"])
        check(p==s["strictBps"],"joint threshold")
        if checked is not None:
            check(checked[1]["min"]==s["oneWorstFen"] and checked[1]["max"]==s["oneBestFen"] and
                  checked[0]["min"]==s["successFen"] and checked[-1]["max"]==s["failureFen"],"fixed five")
        if p is not None:
            before=s["failureFen"]*(10001-p)+s["successFen"]*(p-1)
            now=s["failureFen"]*(10000-p)+s["successFen"]*p
            check(now>0 and (p==0 or before<=0),"threshold crossing")
        result.append(dict(mode=mode,noticeLagS=lag,extraEachEndS=extra,refundPct=pct,allPositiveBps=each,
            jointBps=p,patterns=checked,successFen=s["successFen"],failureFen=s["failureFen"]))
    return result


def hidden(pub):
    # Firm price and all remaining work held fixed; N0 and N2 carry the same base duty.
    items=[]
    for policy in ("N0","N2"):
        xs=[v for v in pub["turnaround"] if v["mode"]==policy]
        cost_cap=min(x["workHeadroom"] for x in xs)
        for hours in (0,1,2):
            add=38*hours*200
            items.append(dict(mode=policy,hours=hours,debit=add,balanceMin=min(x["work"] for x in xs)-add,
                passCount=sum(x["work"]-add>=TARGET for x in xs),
                commonFeeCap=min(x["feeCeiling"] for x in xs)-add,
                maxMoreSeconds=18*(cost_cap//38)))
    return items


def finance(d,ledger,book,detail):
    part,channels=lanes(d,ledger)
    total=ledger["totals"]
    check(sum(q["contribution"] for q in part.values())-total["salaryFen"]==total["profitFen"],
          "reconcile contribution")
    policy=reserve(book,detail)
    return dict(byLane=part,byChannel=channels,patterns=policy,baseExposure=hidden(book),
                quoteHeadroomPct=decomposition(total,d["rate"]),
                negative=[k for k,v in part.items() if v["contribution"]<0],
                beforeWages=sum(x["contribution"] for x in part.values()),
                stopNegative=[k for k,v in ledger["stop"].items() if v["preSalaryContributionFen"]<0],
                anchorCases=d["receipts/anchors"]["contracts"])
