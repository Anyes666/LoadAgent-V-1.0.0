"""Necessary costs only. No vehicle assignment or revenue from hypothetical customers."""
from collections import defaultdict
from fractions import Fraction
from functools import lru_cache
from itertools import combinations
import sys
from .evidence import DATA
from .archive import Run, check, dump, read, DESIGN

def ceil(n,d):
    return (n+d-1)//d

def supports(points):
    """Return nonnegative lower supports y=a+b*x that hold at every catalog capacity."""
    check(points and all(type(x) is int and type(y) is int and x>0 and y>0 for x,y in points),"invalid cost points")
    lines={(Fraction(min(y for x,y in points)),Fraction(0)),
           (Fraction(0),min(Fraction(y,x) for x,y in points))}
    for (x,y),(p,q) in combinations(points,2):
        if x==p:
            continue
        b=Fraction(y-q,x-p)
        a=y-b*x
        if a>=0 and b>=0 and all(a+b*w<=f for w,f in points):
            lines.add((a,b))
    # A common denominator lets the large ledger stay integer-valued.
    return tuple(sorted((a.numerator*b.denominator,b.numerator*a.denominator,
                         a.denominator*b.denominator) for a,b in lines))

@lru_cache(maxsize=12)
def catalog(trucks,target):
    check(type(target) is int and target>=0 and trucks,"target or catalog")
    return tuple((max(t[i] for t in trucks),supports([(t[i],t[2]+target) for t in trucks])) for i in (0,1))

def minimum(dims,g,v):
    check(type(g) is type(v) is int and min(g,v)>0,"mass and volume")
    fewest=max(ceil(g,dims[0][0]),ceil(v,dims[1][0]))
    value=max(ceil(a*fewest+b*q,den) for (_,lines),q in zip(dims,(g,v),strict=True) for a,b,den in lines)
    return fewest,value

def group(records):
    pools={k:defaultdict(lambda:[0,0,0,0]) for k in ("unrestricted","lane","departure","segregated")}
    for lane,time,channel,g,v,pay in records:
        check(channel in ("RISK","SPECIAL","NORMAL","FALLBACK") and type(time) is int and
              type(g) is type(v) is type(pay) is int and min(g,v)>0 and pay>=0 and lane,"demand row")
        kind=channel if channel in ("RISK","SPECIAL") else "GENERAL"
        for who,key in zip(pools.values(),[0,lane,(time,lane),(time,lane,kind)],strict=True):
            a=who[key]
            a[0]+=g
            a[1]+=v
            a[2]+=pay
            a[3]+=1
    return pools

def evaluate(pools,records,trucks,target,budget):
    dims=catalog(trucks,target)
    unfit=sum(not any(g<=pg and v<=pv for pg,pv,_ in trucks) for _,_,_,g,v,_ in records)
    result={}
    for mode,pool in pools.items():
        n=cost=fixed=short=pay=qty=0
        for g,v,fee,size in pool.values():
            c,b=minimum(dims,g,v)
            n+=c
            cost+=b
            fixed+=int(fee<b)
            short+=max(0,b-fee)
            pay+=fee
            qty+=size
        check(qty==len(records) and pay==sum(x[-1] for x in records),"service accounting")
        result[mode]=dict(groups=len(pool),vehiclesAtLeast=n,salesFloorFen=cost,
            belowFloorGroups=fixed,noCrossSubsidyGapFen=short,signedAtInvoiceFen=cost-pay,
            outsideSalesAtInvoiceFen=max(0,cost-pay),outsideSalesAtBudgetFen=max(0,cost-budget),
            buyerBalanceCeilingFen=budget+1-cost,
            excluded=unfit>0 or cost>budget,monetaryExclusion=cost>budget)
    for a,b in zip(result.values(),list(result.values())[1:]):
        check(a["salesFloorFen"]<=b["salesFloorFen"] and a["vehiclesAtLeast"]<=b["vehiclesAtLeast"],"monotonicity")
    return dict(targetFen=target,oversizeOrders=unfit,tests=result)

def audit(data,arms,stats,ledger,fleet):
    s=arms[stats["id"]]
    records=[]
    check(len(ledger)==stats["n"],"row count")
    for k,row in enumerate(ledger):
        check(row["i"]==k,"ledger order")
        if row["trip"]>=0:
            continue
        idx=data["stream"][k][1]
        v,g,n=s["plans"][idx]["book"]
        check(n==1 and g==row["assignedG"] and row["originRelease"]<=row["exit"],"tender")
        records.append((s["templates"][idx]["lane"],row["exit"],row["route"],g,v,row["transport"]))
    a=stats["account"]
    budget=a["finances"]["bookBudgetFen"]-1
    pay=sum(x[-1] for x in records)
    check(len(records)==stats["bought"] and pay==a["finances"]["purchaseFen"]
          and budget-pay+1==a["finances"]["netRosterFen"],"buyer invoice")
    summary=dict(orders=len(records),paidFen=pay,budgetFen=budget,
        weightG=sum(x[3] for x in records),volumeMm3=sum(x[4] for x in records),profiles={})
    pools=group(records)
    for size,limit in [("all",17500),("to13",13000)]:
        trucks=tuple((t["payload_g"],t["limit_mm3"],t["cost_fen"]) for t in fleet
                   if t["source"]=="CONTRACT" and t["mm"][0]<=limit)
        check(len(trucks)==(5 if size=="all" else 4),"candidate catalog")
        summary["profiles"][size]={k:evaluate(pools,records,trucks,goal,budget)
            for k,goal in (("cost",0),("target",DESIGN["target_fen"]))}
    return summary

def run(validation,lot):
    with Run("supply",f"supply {validation} {lot}",["supply.py","supply.md","evidence.py"],
             validation=validation,model=lot,stage="POST_HOC_REQUIREMENTS") as r:
        p,v,m=r.source(validation,"validation",["summary.json"])
        _,w,_=r.source(lot,"lots",["model.json"])
        f,_,_=r.anchor(DATA,["vehicles.json"])
        check(m["data_hash"][lot]==r.m["data_hash"][lot],"model hash")
        data=read(w/"model.json")
        arms={s["id"]:s for s in data["scenarios"]}
        cases=read(p/"summary.json")["cases"]
        fleet=read(f/"vehicles.json")["templates"]
        output={}
        for key,s in cases.items():
            r.note("S2 necessary seller revenue "+key)
            path=key+".json"
            detail=read(r.pin(path,v/path,m["private_hashes"][path]))
            output[key]=audit(data,arms,s,detail["ledger"],fleet)
        dump(r.out/"supply.json",dict(cases=output,unit="fen",physicalVerified=False,
             confirmedShare=None,realQuotes=None,optimization=False,independent=False))

if __name__=="__main__":
    run(*sys.argv[1:])
