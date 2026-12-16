"""Intersections of already computed conditions. No new jobs, vehicle assignments or allocations."""
from .archive import check
from .mechanics import CHARGE,TARGET,ceil,ticket_price
from .slotbook import _quote
from .tables import create,yuan,flag


def endpoints(a,b):
    check(type(a) is int and type(b) is int and min(a,b)>=0,"rate interval")
    return [a,b] if a<=b else None


def bill_counterexample(price,other,nominal,grams,volume,n):
    """An aggregate-compatible invoice disproves uniform strict dominance at price."""
    check((n,grams,volume)==(38,34720000,95550000000),"invoice scope")
    for w in (900000,900314):
        v=2500000000
        last_g=grams-(n-1)*w
        last_v=volume-(n-1)*v
        check(0<v<=3200*w and 0<last_v<=3200*last_g,"example shape")
        actual=other+(n-1)*ticket_price(v,w,(price,1))+ticket_price(last_v,last_g,(price,1))
        if actual<=nominal:
            return dict(firstG=w,firstV=v,lastG=last_g,lastV=last_v,count=n-1,price=price,
                        cost=actual,ownSaving=actual-nominal)
    raise ValueError("no counterexample")


def robust(p,case):
    n=p["bills"]
    lo=max(p["rawG"]*3200,p["rawV"])
    own=p["cashCost"]
    other=case["retained"]+n*case["transferPerBill"]
    check(other==case["other"] and 0<=other<own,"buyer items")
    # At q fen per tonne, even n roundings cannot subtract more than n/2 fen.
    first=((2*(own-other)+n)*CHARGE)//(2*lo)+1
    floor=other+ceil(2*lo*first-n*CHARGE,2*CHARGE)
    check(first==case["sufficientRateFen"] and floor>own and first>1,"safe threshold")
    counter=bill_counterexample(first-1,other,own,p["rawG"],p["rawV"],n)
    return dict(retained=case["retained"],transfer=case["transferPerBill"],other=other,rate=first,
                atLeastSaved=floor-own,counter=counter,
                currentLower=case["lowerSavings"],uniformAtCurrent=case["lowerSavings"]>0)


def branches(d,results):
    ext=d["history/EXT"]
    bills=[]
    for b in d["history/buses"]:
        charges=[max(3200*ext[i]["grams"],ext[i]["cube"]) for i in b["ids"]]
        bills.append((charges,b["extra"]))
    t=results["ledger"]["totals"]
    check(len(bills)==t["buses"] and sum(len(q) for q,_ in bills)==t["localTickets"],"buses")
    p=results["parity"]
    freq=len(d["own/N0"])
    prior=results["reserved"]["prior"]
    check(freq==5 and p["addedCash"]*freq+t["profitFen"]==prior["slotProfit"],"same obligations")
    local=t["quote"]
    cash=t["revenueFen"]-t["otherFixedFen"]
    check(_quote(bills,cash,*d["rate"])==local,"independent budget")
    joint=cash+freq*p["addedCash"]
    both=_quote(bills,joint,*d["rate"])
    # Independently price at the exact crossing using grams and mm³.
    for q,remaining in ((local,cash),(both,joint)):
        last=q["maximumRateFenPerBillableTonne"]
        for i,key in enumerate(("netAtMaximumFen","netAtNextFen")):
            due=0
            for bus in d["history/buses"]:
                items=[ext[j] for j in bus["ids"]]
                detail=sum(ticket_price(x["cube"],x["grams"],(last+i,1)) for x in items)
                minimum=12090+2*sum(x["work"] for x in items)
                due+=max(detail,minimum)
            check(remaining-due==q[key] and ((q[key]>=0)==(i==0)),"verify crossing")
    rows=[]
    for case in p["charging"]:
        x=robust(p,case)
        for name,q in (("local",local),("combined",both)):
            x[name]=endpoints(x["rate"],q["maximumRateFenPerBillableTonne"])
        rows.append(x)
    return dict(local=local,combined=both,targets=rows,baseProfit=p["addedCash"],
                combinedProfit=prior["slotProfit"],baseVisits=freq)


def lines(d,results):
    caps=results["capacity"]["rows"]
    clocks=results["screens"]["rows"]
    best=results["proof"]["strict"]
    summaries=[]
    for a in d["network"]:
        key=a["code"]
        unlimited=[x for x in caps if x["pool"]=="S" and x["location"]==key and x["mode"]=="P"]
        point=[s for s in clocks if s["pool"]=="S1" and s["clock"]=="FLEX" and
               s["location"] in a["points"] and s["netUpper"] is not None]
        check(len(unlimited)==5 and len(point)>0,"line coverage")
        def value(r):
            if (key,r["length"])==(best["location"],best["length"]):
                return min(r["net"],best["netCap"])
            return r["net"]
        cur=max(x["netUpper"] for x in point)
        free=max(map(value,unlimited))
        a0=cur-TARGET
        j0=max(x["feeUpper"] for x in point)
        a1=free-TARGET
        j1=max(min(value(x)-TARGET,x["joint"]) for x in unlimited)
        margin=max(value(x)-x["fee"] for x in unlimited)
        check(cur<=free and j0<=a0 and j1<=a1 and margin<TARGET,"consistent grouping")
        summaries.append(dict(code=key,name=a["name"],limitedNet=cur,limitedACharge=a0,limitedCombined=j0,
                        unrestrictedNet=free,unrestrictedACharge=a1,unrestrictedCombined=j1,
                        belowAtZero=a1<0,margin=margin,missing=TARGET-margin))
    return summaries


def compute(d,r):
    return dict(conditions=branches(d,r),lines=lines(d,r),externalEvidence=False,authorized=False)


def export(results):
    def display(pair):
        return "无交集" if pair is None else " 至 ".join(map(yuan,pair))
    c=results["conditions"]
    a=create("A_原时钟和放开货量",
           "编号 专线 原时钟同点最高净额界元 原时钟仅A车费界元 原时钟联合车费界元 "
           "放开数量同线净额界元 放开数量仅A车费界元 放开数量联合车费界元 即使零车费仍未达A 现价A上界元 现价单车最低缺口元",
           ([x["code"],x["name"],*[yuan(x[k]) for k in ("limitedNet","limitedACharge","limitedCombined",
             "unrestrictedNet","unrestrictedACharge","unrestrictedCombined")],
             flag(x["belowAtZero"]),yuan(x["margin"]),yuan(x["missing"])] for x in results["lines"]))
    b=create("B_同一费率的成立区间",
           "底货额外保留元 每票交接元 原价最小节省下界元 原价可保证节省 统一严格节省最低整分单价 该价至少节省元 "
           "低一分反例首37票每票克 末票克 低一分示例自运节省元 本地不亏单价上限 含底货不亏单价上限 "
           "与本地不亏交集 与组合不亏交集",
           ([yuan(t["retained"]),yuan(t["transfer"]),yuan(t["currentLower"]),flag(t["uniformAtCurrent"]),
             yuan(t["rate"]),yuan(t["atLeastSaved"]),t["counter"]["firstG"],t["counter"]["lastG"],
             yuan(t["counter"]["ownSaving"]),*[yuan(c[k]["maximumRateFenPerBillableTonne"])
             for k in ("local","combined")],display(t["local"]),display(t["combined"])] for t in c["targets"]))
    return dict([a,b])
