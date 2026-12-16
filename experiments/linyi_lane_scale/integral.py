"""Whole-ticket certificates for residual start times. Does not materialize any itinerary."""
from collections import Counter
from fractions import Fraction
from itertools import product
from .archive import check
from .mechanics import DUE,FIX,TARGET,check_source,select
from .supports import projected

BIG=100000
K=27
CAP=K*4


def ratios(triples):
    caps=[max(Fraction(x[0],x[d]) for x in triples) for d in (1,2)]
    return [[x.numerator,x.denominator] for x in caps]


def remainder(items,limit=4500):
    check(all(min(t)>0 for t in items),"positive cell width")
    if not items:
        return dict(net=0,unitG=[0,1],unitCell=[0,1],base=limit,above=0)
    g,u=ratios(items)
    return dict(net=sum(n for n,_,_ in items),unitG=g,unitCell=u,base=limit,
                above=sum(max(0,n-u*limit) for n,_,u in items))


def cut(rest,g,cells):
    check(min(g,cells)>=0,"capacity")
    a,b=rest["unitG"]
    x,y=rest["unitCell"]
    return min(rest["net"],g*a//b,cells*x//y,cells*rest["base"]+rest["above"])


def certificate(triples,grams,cells,threshold):
    check(min(grams,cells,threshold)>0 and all(min(x)>0 for x in triples),"units")
    high=Counter(x for x in triples if x[0]>=BIG)
    small=remainder([x for x in triples if x[0]<BIG])
    groups=sorted(high,reverse=True)
    check(len(groups)<=3,"aggregate scope")
    tested=unfitted=0
    highest=0
    byNumber={}
    for counts in product(*(range(high[t]+1) for t in groups)):
        tested+=1
        net,g,c=(sum(k*t[i] for k,t in zip(counts,groups)) for i in range(3))
        if g>grams or c>cells:
            unfitted+=1
            continue
        total=net+cut(small,grams-g,cells-c)
        n=sum(counts)
        byNumber[n]=max(byNumber.get(n,0),total)
        highest=max(highest,total)
    return dict(classes=[[*t,high[t]] for t in groups],other=small,cases=tested,tooBig=unfitted,
                byNumber=[[k,byNumber[k]] for k in sorted(byNumber)],netCap=highest,
                threshold=threshold,gap=threshold-highest,notExcluded=highest>=threshold)


def repeat_bound(points,capacity):
    """Bound copies of the strongest per-cell template; relax all others."""
    check(points and min(u for n,u in points)>0,"projection dimension")
    ranked=sorted(points,key=lambda r:Fraction(*r),reverse=True)
    n,c=ranked[0]
    # Equal leaders would only weaken the cut; the relaxation still holds.
    ratio=max((Fraction(*x) for x in ranked[1:]),default=Fraction(0))
    k,free=divmod(capacity,c)
    cap=n*k+free*ratio.numerator//ratio.denominator
    return dict(room=capacity,leader=n,units=c,second=[ratio.numerator,ratio.denominator],count=k,
                free=free,upper=cap)


def residual(d,caps,screen,remaining):
    ts,vehicles=check_source(d)
    v=vehicles[-1]
    check(v.length==17500 and CAP==108 and v.mass==40000000,"certificate class")
    a=[r for r in caps["rows"] if r["pool"]=="S" and r["mode"]=="P" and r["level"]=="lane"]
    check(len(a)==60,"classes")
    b=max(a,key=lambda z:z["A"])
    check(b["location"]=="L11" and b["length"]==v.length,"scope change")
    spectrum=[(t.net,projected(t,v,K)) for j,t in ts.items()
              if select(d["labels"][j],"S") and t.stop.startswith("L11")]
    tight=repeat_bound(spectrum,CAP)
    tight.update(fee=v.fee,original=b["earlyBound"],fractional=b["net"],
        bestOther=max(x["A"] for x in a if x!=b),gap=v.fee+TARGET-tight["upper"])
    check(tight["original"]>=tight["fractional"]>=tight["upper"] and
          tight["upper"]-v.fee>=tight["bestOther"],"largest class")
    # The EITHER certificate has no dependence on fixed direction. Intersect it with
    # the gross supply ceiling, which also has no orientation assumption.
    rotate=[]
    for row in caps["rows"]:
        if row["pool"]!="S" or row["mode"]!="EITHER" or row["level"]!="lane" or not row["fit"]:
            continue
        src,=[x for x in screen["rows"] if x["pool"]=="S" and x["clock"]=="FLEX" and
              x["location"]==row["location"] and x["length"]==row["length"]]
        rotate.append(dict(location=row["location"],length=row["length"],stock=src["supplyMax"],
            upper=row["net"],fee=row["fee"],A=min(src["supplyMax"],row["net"])-row["fee"]))
    check(len(rotate)<=60,"optional turn")
    stock=[(x["scan"],ts[idx%1399]) for x,(_,idx) in zip(d["history/EXT"],d["model"]["stream"],strict=True)
           if idx%1399 in ts and x["point"]=="L04-P01"]
    check(len(stock)==773,"residual population")
    unique={}
    for candidate in remaining["rows"]:
        check(candidate["location"] in ("L04-P01","L04") and candidate["pool"]=="B" and
              candidate["length"]==17500 and candidate["clock"] in ("FLEX","RESERVE"),"other unresolved")
        key=(candidate["clock"],candidate["startS"])
        unique.setdefault(key,set()).add(candidate["location"])
    signatures=[]
    for (clock,time),places in sorted(unique.items()):
        check(places=={"L04-P01","L04"},"duplicate area semantics")
        start=time if clock=="FLEX" else time-DUE+FIX
        triples=[(t.net,t.g,projected(t,v,K)) for scan,t in stock if start<=scan<=start+DUE-FIX]
        cert=certificate(triples,v.mass,CAP,v.fee+TARGET)
        check(all(c["stock"]==sum(t[0] for t in triples) for c in remaining["rows"]
                  if (c["clock"],c["startS"])==(clock,time)),"time membership")
        signatures.append(dict(**cert,clock=clock,time=time,tickets=len(triples)))
    check(len(signatures)*2==len(remaining["rows"]),"one-line-one-point")
    funnel=[]
    for rec in screen["summary"]:
        if rec["level"]!="stop":
            continue
        check(rec["remaining"]==0 or (rec["pool"]=="B" and rec["length"]==17500),"other screen")
        selected=[x for x in signatures if x["clock"]==rec["clock"]] if rec["remaining"] else []
        check(len(selected)==rec["remaining"],"integer coverage")
        funnel.append(dict(**rec,integer=sum(x["notExcluded"] for x in selected),
               lastUpper=max((x["netCap"] for x in selected),default=None)))
    return dict(focus=tight,rotation=rotate,clocks=funnel,
        proofWindows=len(signatures),wholeRemaining=sum(x["integer"] for x in funnel),
        priorCount=len(remaining["rows"]),tested=sum(x["cases"] for x in signatures)),signatures
