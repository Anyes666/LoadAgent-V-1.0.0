"""Check the post-hoc limits on a fixed manifest. Pure Python 3.10+, no simulation."""
from collections import Counter,defaultdict
from pathlib import Path
import json

DAYS=(1,7,14,30)
MAPS=("STOP","LINE","NET")
TYPES=("CLASS_SIZE","CLASS","SIZE","OPEN")
SCORES=(0,270_000,285_000,297_000,300_000)
TARGET=300_000
LOSS=(0,1,5)

def require(ok,reason):
    if not ok:
        raise ValueError(reason)

def read(f):
    return json.loads(f.read_bytes())

def pool_key(p,scope,service):
    stop,kind,tier=p["key"].split("/")
    require(tier in ("N","L") and len(stop.split("-"))==2,"unusable pool identifier")
    geo={"STOP":stop,"LINE":stop.split("-")[0],"NET":"*"}[scope]
    return geo,kind if service in ("CLASS_SIZE","CLASS") else "*",tier if service in ("CLASS_SIZE","SIZE") else "*"

def rights(ordinary,calls,scope,service):
    require(scope in MAPS and service in TYPES,"unknown rights")
    limit=Counter()
    keys={}
    for j,p in ordinary.items():
        k=pool_key(p,scope,service)
        keys[j]=k
        limit[k]+=1+p["quota"]
    requested=Counter()
    accepted=Counter()
    denials=[]
    for v in calls:
        t=v["cut"]
        k=keys[v["pool"]]
        d=t//86400
        requested[d,t,k]+=1
        if requested[d,t,k]>limit[k] or accepted[d,k]>=2*limit[k]:
            denials.append(v)
        else:
            accepted[d,k]+=1
    clips=Counter()
    for (d,t,k),n in requested.items():
        clips[d,k]+=min(limit[k],n)
    analytic=sum(min(x,2*limit[k]) for (d,k),x in clips.items())
    require(len(calls)==analytic+len(denials) and sum(accepted.values())==analytic,"simultaneous rights")
    return dict(groups=len(limit),window=sum(limit.values()),daily=sum(limit.values())*2,
        denied=len(denials),tickets=sum(len(v["ids"]) for v in denials),
        net=sum(v["net"] for v in denials),dates=len({v["cut"]//86400 for v in denials}),
        stops=len({ordinary[v["pool"]]["key"].split("/")[0] for v in denials}),
        funded=(len(denials)==0))

def extra(gaps,prior):
    """Worst top-up when either of the two original profit margins can hit the floor."""
    return sum(max(0,g-prior)*count for g,count in gaps.items())

def floor(gaps,amount):
    require(all(0<=g<=TARGET and n>0 for g,n in gaps.items()),"invalid gap")
    if amount<=0:
        return dict(floor=None,balance=None,previous=None,fullTargetBalance=amount)
    low,high=-1,TARGET
    while low+1<high:
        mid=(low+high)//2
        if amount>extra(gaps,mid):
            high=mid
        else:
            low=mid
    balance=amount-extra(gaps,high)
    before=amount-extra(gaps,high-1) if high else None
    # A second derivation uses the affine envelope of sorted positive-part sums.
    n=spent=closed=0
    for g,m in sorted(gaps.items(),reverse=True):
        n+=m
        spent+=g*m
        closed=max(closed,(spent-amount)//n+1)
    require(high==closed and balance>0 and (before is None or before<=0),"boundary rounding")
    return dict(floor=high,balance=balance,previous=before,fullTargetBalance=amount)

def budgets(case,buses,denied,idle):
    a=case["account"]
    require(all(v["inc"]==v["purchase"]-v["extra"] and v["topup"]==max(0,-v["inc"]) for v in buses),"supplier debit")
    paid=sum(v["purchase"]+v["topup"] for v in buses)
    require(a["netProtected"]==a["beforeTransfer"]-paid,"buyer envelope")
    gaps=Counter(max(0,TARGET-max(v["inc"],0)) for v in buses)
    ledger={}
    for pay in ("salary","fullRoster"):
        for loss in LOSS:
            haircut=(case["total"]["net"]*loss+50)//100
            available=a["netProtected"]-haircut-(a[pay]-a["salary"])
            data=floor(gaps,available)
            margins={str(g):available-extra(gaps,g) for g in SCORES}
            require(margins[str(TARGET)]==available,"base check")
            data.update(available=available,haircut=haircut,grid=margins,
                maxExtraFen=available-1 if available>0 else None,
                perDeniedFen=(available-1)//denied if available>0 and denied else None,
                perUnusedFen=(available-1)//idle if available>0 and idle else None)
            ledger[f"{pay}_{loss}"]=data
    return dict(short=sum(g*n for g,n in gaps.items()),dependent=len(buses)-gaps[0],cases=ledger)

def audit(root):
    root=Path(root)
    pools=read(root/"data/pools.json")
    ordinary={j:p for j,p in enumerate(pools) if p["key"].split("/")[-1] in ("N","L")}
    require(len(ordinary)==165 and sum(v["quota"]+1 for v in ordinary.values())==373,"capacity anchors")
    cases=read(root/"evidence/supplement.json")["cases"]
    existing=read(root/"evidence/rights.json")
    stress=read(root/"evidence/risk.json")["terms"]
    book={}
    for d in DAYS:
        for mode in ("C4E","C4I"):
            label=f"{d}_{mode}"
            s=cases[label]
            lines=sorted(read(root/f"data/buses/{label}.json"),key=lambda v:(v["cut"],v["bus"]))
            original=existing[label]
            require(all(v["pool"] in ordinary and v["poolKey"]==pools[v["pool"]]["key"] for v in lines),"pool drift")
            require(len(lines)==original["used"] and len(set(v["bus"] for v in lines))==len(lines),"calls")
            require(s["n"]==s["sent"]==s["scan48"] and sorted(i for v in lines for i in v["ids"])==list(range(s["n"])),"fixed manifest")
            grid={geo+"_"+tier: rights(ordinary,lines,geo,tier) for geo in MAPS for tier in TYPES}
            start=grid["STOP_CLASS_SIZE"]
            require([start[k] for k in ("denied","tickets","net")]==[original[k] for k in
                ("combinedShort","affectedTickets","affectedNet")],"fixed anchor")
            require(grid["NET_OPEN"]["funded"],"global anchor")
            for geo in MAPS:
                for k in ("CLASS","SIZE"):
                    require(grid[geo+"_CLASS_SIZE"]["denied"]>=grid[geo+"_"+k]["denied"]>=grid[geo+"_OPEN"]["denied"],"service nesting")
            for tier in TYPES:
                require(grid["STOP_"+tier]["denied"]>=grid["LINE_"+tier]["denied"]>=grid["NET_"+tier]["denied"],"geo nesting")
            terms=stress[label]["terms"]
            idle=original["activeDates"]*746-len(lines)
            require(terms["idleRights"]==idle and idle>=0,"idle rights")
            cash=budgets(s,lines,start["denied"],idle)
            require(cash["dependent"]==terms["needsBase"] and cash["short"]==terms["requiredPreexisting"]
                   and cash["cases"]["fullRoster_0"]["available"]==terms["fullStaff"]
                   and cash["cases"]["salary_1"]["available"]==terms["netAfterOnePct"]
                   and cash["cases"]["salary_5"]["available"]==terms["netAfterFivePct"],"payment anchor")
            book[label]=dict(groups=grid,ledger=cash,days=original["activeDates"],idle=idle,used=len(lines))
    shared={}
    for mode in ("C4E","C4I"):
        floors={}
        for k in book["1_"+mode]["ledger"]["cases"]:
            outcomes=[book[f"{d}_{mode}"]["ledger"]["cases"][k]["floor"] for d in DAYS]
            floors[k]=None if None in outcomes else max(outcomes)
        shared[mode]=dict(guarantee=floors,access=[q for q in book["1_"+mode]["groups"]
            if all(book[f"{d}_{mode}"]["groups"][q]["funded"] for d in DAYS)])
    return dict(cases=book,shared=shared,technical="PASS",contractObserved=False,actualProfit=None,
                rescheduling=False,optimization=False,externalSafety=None,gate="NO_GO")

if __name__=="__main__":
    root=Path(__file__).resolve().parent
    check=audit(root)
    require(check==read(root/"evidence/contract_scope.json"),"contract summary mismatch")
    print("Entitlements and cash limits matched for 8 cases, 96 partitions and 48 cash scenarios.")
