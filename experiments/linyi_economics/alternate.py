"""A second interval computation for the effect of the definition of 3,000 yuan."""
from bisect import bisect_right
from collections import defaultdict
from itertools import accumulate
from math import prod

from .atoms import need

MOVE = 1597
WORK = 2427
BOUND = 300000
UNIT = 10**7


def values(p, x, cash_credit):
    """Independent reconstruction of the optimistic contribution per ticket."""
    us=p["units"]
    n=len(us)
    mass=sum(u["tareG"]+u["netG"] for u in us)
    cube=sum(prod(u["mm"]) for u in us)
    area=sum(u["mm"][0]*u["mm"][1] for u in us)
    need(mass>=p["weightG"] and cube>=p["declaredMm3"] and p["packed"]==[cube,mass,1]
         and area==p["area"] and n>0, "registered dimensions no longer a relaxation")
    seconds=sum(8+u["times"]["PRESENT"]+u["times"]["LOAD"] for u in us)
    need(all(u["times"]["POSITION"]==8 for u in us), "positioning")
    per=n*{"LOOSE":300,"BUNDLE":500,"FRAME":3500,"SKID":3500}[p["kind"]]
    # No prior authorization is presumed. Ignore extra storage/exam for a favorable bound.
    labor=45*(1+p["intakeN"])+(0 if p["auto"] else 212)
    labor+=30*(1+p["intakeN"])+240+60*(p["pieces"]+n)+35*n
    variable=per+(2260+seconds+17)//18+(5*seconds)//3
    a=p["netFreightFen"]
    c=cash_credit+x["transfer"]+x["preWait"]+x["readyWait"]+x["postWait"]-variable-2*seconds
    b=a-variable-4*seconds-labor
    return (mass,cube,area),(a,c,b,a+c)


def credits(ext,buses):
    credit={}
    for bus in buses:
        ids=bus["ids"]
        m={i:max(2*ext[i]["work"],ext[i]["price"]) for i in ids}
        actual=bus["purchase"]+bus["topup"]
        left=max(actual-sum(m.values()),0)
        for n,i in enumerate(ids):
            need(i not in credit and i==ext[i]["i"], "ticket outside original bus")
            credit[i]=m[i]+(left+len(m)-1-n)//len(m)
        need(sum(credit[i] for i in ids)>=actual,"refund allocation")
    need(len(credit)==len(ext),"coverage")
    return credit


def factors(spec, floor):
    weight=[(v,0) for v in spec["mass_yuan_t"]]
    cube=[(0,v) for v in spec["cube_yuan_m3"]]
    raw=[(1000*a,b,0) for a,b in [(0,0)]+weight+cube+spec["mixed"]]
    area=[(0,0,1000*f) for f in floor]
    return raw,area


def multiply(r,x):
    return r[0]*x[0]+r[1]*x[1]+r[2]*x[2]


def series(entries,coeffs,limits):
    """Prefix sums in scan order. Right end is inclusive, including ties."""
    scans=[x[0] for x in entries]
    anchors=[(j,bisect_right(scans,when+170540)) for j,when in enumerate(scans)
             if j==0 or scans[j-1]!=when]
    out=[[[None]*4 for i in anchors] for _ in limits]
    for coeff in coeffs:
        weighted=[multiply(coeff,dim) for _,dim,terms in entries]
        caps=[multiply(coeff,lim) for lim in limits]
        for h in range(4):
            pre=list(accumulate((max(0,row[2][h]*UNIT-w) for row,w in zip(entries,weighted)),initial=0))
            residual=[pre[b]-pre[a] for a,b in anchors]
            for k,limit in enumerate(caps):
                for item,extra in zip(out[k],residual):
                    u=(limit+extra)//UNIT
                    if item[h] is None or item[h]>u:
                        item[h]=u
    return out


def window(caps,fee):
    a,c,b,ac=caps
    margin=b-WORK-fee
    gate=a>=fee+BOUND
    cheaper=c>fee+MOVE
    together=gate and cheaper and ac>2*fee+BOUND+MOVE
    return (gate,cheaper,together,together and margin>=0,together and margin>=BOUND,margin)


def one(groups,fleet,rules,scope,same):
    limits = [(t["payload_g"],t["limit_mm3"],prod(t["mm"][:2])) for t in fleet]
    counters={}
    for t in fleet:
        for area in ("FREE","ONE"):
            counters[t["mm"][0],area]=dict(scope=scope,group=same,shape=area,length=t["mm"][0],
                fee=t["cost_fen"],windows=0,net=0,cheaper=0,pre=0,floorZero=0,floorTarget=0,
                bestStar=None,bestA=None,bestCash=None,points=set())
    for key,items in sorted(groups.items()):
        items.sort(key=lambda row:row[0])
        free=series(items,rules[0],limits)
        area=series(items,rules[1],limits)
        for t,base,other in zip(fleet,free,area):
            for shape in ("FREE","ONE"):
                q=counters[t["mm"][0],shape]
                for a,b in zip(base,other):
                    bound=a if shape=="FREE" else [min(x,y) for x,y in zip(a,b)]
                    seen=window(bound,t["cost_fen"])
                    for idx,k in enumerate(("net","cheaper","pre","floorZero","floorTarget")):
                        q[k]+=int(seen[idx])
                    q["windows"]+=1
                    if seen[3]:
                        q["points"].add(key[0])
                    for k,v in (("bestStar",seen[5]),("bestA",bound[0]-q["fee"]),
                                ("bestCash",bound[1]-q["fee"]-MOVE)):
                        q[k]=v if q[k] is None else max(q[k],v)
    for z in counters.values():
        z["points"]=sorted(z["points"])
        need(z["floorTarget"]<=z["floorZero"]<=z["pre"]<=min(z["net"],z["cheaper"]),"gate order")
    return list(counters.values())


def compare(ext,buses,ps,model,groups,fleet,spec,floor,summary):
    credit=credits(ext,buses)
    rules=factors(spec,floor)
    frames={}
    profiles=set()
    result=[]
    for i,x in enumerate(ext):
        j=model["stream"][i][1]%len(ps)
        p=ps[j]
        if p["channel"]=="STANDARD":
            profiles.add(j)
            frames[i]=(j,(x["scan"],*values(p,x,credit[i])))
    need(len(profiles)==640,"standard count")
    for scope in ("STRICT","STANDARD"):
        for how in ("STOP","SENDER"):
            by=defaultdict(list)
            for j,entry in frames.values():
                if scope=="STANDARD" or model["templates"][j]["eligible"]:
                    key=ps[j]["stop"],groups["sender"][j] if how=="SENDER" else None
                    by[key].append(entry)
            result.extend(one(by,fleet,rules,scope,how))
    for z in result:
        past=next(x for x in summary["results"] if x["period"]=="REPLAY30" and
                  all(x[k]==z[k] for k in ("scope","length","group")))
        need(z["windows"]==past["windows"] and z["pre"]<=past["jointPass"] and
             z["bestA"]<=past["ceilingNet"]-z["fee"], "not a refinement")
    return dict(rows=result,allProfiles=len(profiles),tickets=len(frames),conditional=True)
