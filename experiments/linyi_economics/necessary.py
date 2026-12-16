"""Necessary conditions for a single hypothetical withdrawal. No plan is generated."""
from collections import Counter, defaultdict
from itertools import product
from .atoms import need, stage, wait, DAY, DUE, TARGET, TIMES

SCALE = 10_000_000
MIN_TRIP = 1800+45+415
MIN_COST = wait(45,6000)+wait(415,6000)+2*415
LOOK = DUE-MIN_TRIP


def bridge_assets(ext, buses):
    """A separable upper bound on any simultaneous carrier refund.

    Partial removal from a nonempty bus avoids at most max(sum(p),sum(h)),
    dominated by sum(max(p,h)). Full cancellation may also release fixed costs.
    Divide only the positive uncovered excess, exactly, across all original tickets.
    """
    vector=[None]*len(ext)
    for n,b in enumerate(buses):
        ids=b["ids"]
        p=[ext[i]["price"] for i in ids]
        h=[2*ext[i]["work"] for i in ids]
        need(ids and b["bus"]==n and sum(p)==b["purchase"] and 12090+sum(h)==b["extra"]
             and sum(p)+b["topup"]==max(sum(p),12090+sum(h)), "old carrier balance")
        m=[max(v,w) for v,w in zip(p,h)]
        left=max(0,b["purchase"]+b["topup"]-sum(m))
        a,k=divmod(left,len(ids))
        for pos,i in enumerate(ids):
            x=ext[i]
            need(x["i"]==i and x["bus"]==n and vector[i] is None and x["packing"]==0 and
                 x["trip"]==-1 and x["transfer"]==2000 and x["limit"]==x["scan"]+DUE,"duplicate or scope")
            vector[i]=m[pos]+a+int(pos<k)+x["transfer"]+sum(x[q] for q in TIMES)
    need(None not in vector,"missing refund bound")
    return vector


def charges(spec):
    q=[(0,0)]+[(a,0) for a in spec["mass_yuan_t"]]+[(0,b) for b in spec["cube_yuan_m3"]]
    q.extend(map(tuple,spec["mixed"]))
    need(all(type(x) is int and x>=0 for pair in q for x in pair), "invalid multiplier")
    return [(1000*a,b) for a,b in q]


def terms(net, asset, g, v, prices):
    need(min(net,asset,g,v)>0,"physical quantities")
    costs=[a*g+b*v for a,b in prices]
    return [max(0,amount*SCALE-c) for amount in (net,asset,net+asset) for c in costs]


def upper(sums,capacity):
    """For any nonnegative price vector u and feasible subset, total <= u*C + sum(z-u*x)+."""
    n=len(capacity)
    return tuple(min(c+sums[start+j] for j,c in enumerate(capacity))//SCALE
                 for start in (0,n,2*n))


def fee_limit(net,cash,both):
    return min(net-TARGET,cash-MIN_COST-1,(both-TARGET-MIN_COST-1)//2)


def classify(rows, model, ps, sender, vector, prices):
    facts=[]
    for i,(x, (a,k)) in enumerate(zip(rows,model["stream"],strict=True)):
        j=k%len(ps)
        p,t=ps[j],model["templates"][j]
        label=stage(p,t)
        need(x["base"]==p["id"] and x["net"]==t["net"] and x["arrival"]==a and
             x["point"]==p["stop"] and x["grams"]==p["weightG"] and x["cube"]==p["declaredMm3"],
             "frozen identity")
        if label in ("EXPERT","ISO"):
            continue
        factors=terms(x["net"],vector[i],x["grams"],x["cube"],prices)
        facts.append((a//DAY,p["stop"],sender[j],label,x["scan"],i,factors))
    return facts


def sweep(data):
    """All distinct earliest-scan anchors. Include a pair at exactly LOOK seconds."""
    data.sort(key=lambda x:(x[0],x[1]))
    active=[0]*len(data[0][2])
    left=right=0
    while left<len(data):
        when=data[left][0]
        while right<len(data) and data[right][0]<=when+LOOK:
            active=[x+y for x,y in zip(active,data[right][2])]
            right+=1
        yield when,right-left,active
        while left<right and data[left][0]==when:
            active=[x-y for x,y in zip(active,data[left][2])]
            left+=1
    need(not any(active),"end of sweep")


def single(facts, fleet, prices, period, group, index, stages):
    by=defaultdict(list)
    eligible=stages[:index+1]
    for day,stop,org,level,scan,i,t in facts:
        if (period=="REPLAY30" or day==0) and level in eligible:
            by[stop,org if group=="SENDER" else None].append((scan,i,t))
    caps=[[a*q["payload_g"]+b*q["limit_mm3"] for a,b in prices] for q in fleet]
    stats=[]
    for q in fleet:
        stats.append(dict(period=period,group=group,scope=stages[index],length=q["mm"][0],fee=q["cost_fen"],
                    tickets=sum(map(len,by.values())),strata=len(by),windows=0,ceilingNet=0,ceilingCash=0,
                    netPass=0,cashPass=0,jointPass=0,strictestCap=None,bestPoint=None,bestSize=None,
                    surviveStops=Counter()))
    for (stop,origin),rows in sorted(by.items()):
        for when,size,sums in sweep(rows):
            for z,c in zip(stats,caps):
                net,cash,both=upper(sums,c)
                limit=fee_limit(net,cash,both)
                fee=z["fee"]
                z["windows"]+=1
                z["ceilingNet"]=max(z["ceilingNet"],net)
                z["ceilingCash"]=max(z["ceilingCash"],cash)
                z["netPass"]+=int(net>=TARGET+fee)
                z["cashPass"]+=int(cash>MIN_COST+fee)
                if limit>=fee:
                    z["jointPass"]+=1
                    z["surviveStops"][stop]+=1
                if z["strictestCap"] is None or z["strictestCap"]<limit:
                    z.update(strictestCap=limit,bestPoint=stop,bestSize=size,bestClock=when,
                             bestNet=net,bestCash=cash,bestSum=both)
    for z in stats:
        z["stops"]=len(z["surviveStops"])
        need(z["windows"]<=z["tickets"] and z["jointPass"]<=min(z["netPass"],z["cashPass"]) and
             (z["strictestCap"]>=z["fee"])==(z["jointPass"]>0),"invalid counts")
    return stats


def scan(ext,buses,model,ps,sender,fleet,spec):
    prices=charges(spec)
    vector=bridge_assets(ext,buses)
    facts=classify(ext,model,ps,sender,vector,prices)
    counts=Counter(f[3] for f in facts)
    need(sum(x[0]==0 for x in facts)==640 and counts["STRICT"]==5712,"development sets")
    stats=[]
    for period,group,idx in product(spec["tests"],spec["groups"],range(len(spec["admit"]))):
        stats.extend(single(facts,fleet,prices,period,group,idx,spec["admit"]))
    need(len(stats)==80,"number of comparisons")
    return dict(results=stats,coefficients=len(prices),minutesNotRounded=True,latestOffset=LOOK,
                threshold=TARGET,leastNew=MIN_COST,counts=counts,screeningOnly=True,
                fullFlow=len(ext),excluded=len(ext)-len(facts))
