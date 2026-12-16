"""Upper bounds for any number of copies of the day-zero cargo profiles.

For an integer k>0, give a span x the integer size ceil((k+1)*x/D)-1.
Any disjoint chain fitting D has transformed sum <=k.  Applying both
axes is justified by longest-path compaction, not an assumption of rows.
"""
from .archive import check
from .mechanics import (TARGET, FIX, DUE, OPER, MOVE, MINIMUM, select,
                        fitting, width_use, check_source)

AXES=[(a,b) for a in range(33) for b in range(7)]
CODES=("P","TURN","EITHER")
FIELDS=("a","b","c","ac","aac","acc","bc","z","list","charge")
IMPOSSIBLE=10**27


def axis(x,d,k):
    check(0<x<=d and k>=0,"axis input")
    return x if k==0 else ((k+1)*x-1)//d


def budgets(v):
    return (v.mass,v.volume,DUE-FIX,*[(a or v.length-250)*(b or v.width-50) for a,b in AXES])


def transformed(t,v,code,cache):
    check(code in CODES,"orientation")
    length,width=v.length-250,v.width-50
    if t.g>v.mass or t.v>v.volume or t.area>v.area or t.sec>DUE-FIX:
        return None
    parts=[]
    for x,y,z in t.unit:
        if z>v.height:
            return None
        key=(code,x,y)
        if key not in cache:
            variants=[]
            for direction,(a,b) in [("P",(x,y)),("TURN",(y,x))]:
                if code not in (direction,"EITHER") or a>length or b>width:
                    continue
                h=[axis(a,length,i) for i in range(33)]
                w=[axis(b,width,i) for i in range(7)]
                variants.append(tuple(m*n for m in h for n in w))
            cache[key]=tuple(map(min,zip(*variants))) if variants else None
        if cache[key] is None:
            return None
        parts.append(cache[key])
    return (t.g,t.v,t.sec,*map(sum,zip(*parts)))


def values(t,credit,nonfee):
    # Maximum prior charge or full service floor, whichever is larger, per ticket.
    # Non-fee and price ceilings are scenarios only when replicated outside the frozen receipts.
    a,b,c=t.net,t.worked,credit-t.cash
    return (a,b,c,a+c,2*a+c,a+2*c,b+c,nonfee-t.cash,t.rawPrice,t.rawQ)


def name(i):
    if i<3:
        return ("g","v","sec")[i]
    return "xy:%s,%s"%AXES[i-3]


def envelope(lines,budget):
    caps=[IMPOSSIBLE]*len(FIELDS)
    names=[""]*len(FIELDS)
    if not lines:
        return {k:0 for k in FIELDS},{"a":"none","b":"none","c":"none"}
    # Every metric uses the same resource for all commodities in its certificate.
    for h,room in enumerate(budget):
        cur=[0]*len(FIELDS)
        for demand,money in lines:
            need=demand[h]
            if need==0:
                for i,z in enumerate(money):
                    if z>0:
                        cur[i]=IMPOSSIBLE
                continue
            for i,z in enumerate(money):
                if z>0 and cur[i]<IMPOSSIBLE:
                    bound=z*room//need
                    if bound>cur[i]:
                        cur[i]=bound
        for i,n in enumerate(cur):
            if n<caps[i]:
                caps[i]=n
                names[i]=name(h)
    check(max(caps)<IMPOSSIBLE,"unbounded")
    return dict(zip(FIELDS,caps)),dict(zip(FIELDS[:3],names[:3]))


def limit(s,after=0):
    # A >= T, company increment >= 1 fen, worked >= after.
    t,c,w=TARGET,MOVE+1,OPER+after
    return min(s["a"]-t,s["c"]-c,s["b"]-w,(s["ac"]-t-c)//2,
               (s["aac"]-2*t-c)//3,(s["acc"]-t-2*c)//3,(s["bc"]-w-c)//2)


def credits(d,tickets):
    best={j:[0,0] for j in tickets}
    for x,(_,idx) in zip(d["history/EXT"],d["model"]["stream"],strict=True):
        j=idx%1399
        if j in best:
            check(tickets[j].rawPrice==x["price"],"original external price")
            costs=x["transfer"]+x["preWait"]+x["readyWait"]+x["postWait"]
            best[j][0]=max(best[j][0],costs+max(x["price"],MINIMUM+2*x["work"]))
            best[j][1]=max(best[j][1],costs)
    return best


def rollup(rows):
    out=[]
    for scope in ("S","B","MATCH1"):
        for pop in ("lane","stop"):
            for code in CODES:
                subset=[s for s in rows if s["pool"]==scope and s["level"]==pop and s["mode"]==code
                        and s["templates"]]
                entries=[r for r in subset if r["fit"]]
                def best(k):
                    if not entries:
                        return None
                    x=max(entries,key=lambda s:s[k]-s["fee"])
                    return dict(location=x["location"],length=x["length"],difference=x[k]-x["fee"])
                out.append(dict(pool=scope,level=pop,mode=code,observed=len(subset),fit=len(entries),
                    A=sum(x["A"]>=TARGET for x in entries),
                    nonnegative=sum(x["joint"]>=x["fee"] for x in entries),
                    postTarget=sum(x["strong"]>=x["fee"] for x in entries),
                    bestA=best("net"),bestWork=best("preWork"),bestGain=best("preGain"),
                    bestJoint=best("joint"),bestStrong=best("strong")))
    return out


def compute(d,census):
    tickets,trucks=check_source(d)
    credit=credits(d,tickets)
    money={j:values(t,*credit[j]) for j,t in tickets.items()}
    locations=[r["location"] for r in census["locations"]]
    before={(x["pool"],x["location"],x["length"]):x["capacity"] for x in census["matrix"]}
    rows=[]
    for v in trucks:
        room=budgets(v)
        cache={}
        for code in CODES:
            demand={j:transformed(t,v,code,cache) for j,t in tickets.items()}
            if code=="P":
                for j,t in tickets.items():
                    q=demand[j]
                    check((q is not None)==fitting(t,v),"single ticket")
                    if q is not None:
                        check(t.area==q[3] and all(width_use(t,v,k)==q[k+3] for k in range(1,7)),"axes")
            for place in locations:
                for scope in ("S","B","MATCH1"):
                    members=[j for j,t in tickets.items() if t.stop.startswith(place)
                             and select(d["labels"][j],scope)]
                    lines=[(demand[j],money[j]) for j in members if demand[j] is not None]
                    caps,bind=envelope(lines,room)
                    current=limit(caps)
                    pressure=limit(caps,TARGET)
                    orig=before[scope,place,v.length]
                    if code=="P":
                        check(len(lines)==orig["admissible"] and caps["a"]<=orig["netCeiling"]
                              and caps["b"]-OPER<=orig["workedCeiling"],"must tighten or match")
                    check(pressure<=current and current<=caps["a"]-TARGET,"joint test")
                    fee=v.fee
                    rows.append(dict(length=v.length,fee=fee,level="lane" if len(place)==3 else "stop",
                        location=place,pool=scope,mode=code,templates=len(members),fit=len(lines),bind=bind,
                        earlyBound=orig["netCeiling"] if code=="P" else None,
                        net=caps["a"],A=caps["a"]-fee,preWork=caps["b"]-OPER,preGain=caps["c"]-MOVE,
                        noRefund=caps["z"]-MOVE,rawPrice=caps["list"],rawQ=caps["charge"],
                        joint=current,strong=pressure,
                        pricePass=[k for k in d["design"]["pricePct"] if current>=(fee*k+50)//100]))
    check(len(rows)==1665,"grid")
    by={(x["location"],x["pool"],x["length"],x["mode"]):x for x in rows}
    for (city,pool,L,m),z in by.items():
        u=by[city,pool,L,"EITHER"]
        check(all(z[k]<=u[k] for k in ("net","preWork","preGain","joint","strong")),"orientation")
    return dict(rows=rows,summary=rollup(rows),coefficients=len(AXES),modes=list(CODES))
