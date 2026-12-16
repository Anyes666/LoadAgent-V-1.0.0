"""Per-service-point business screens. No order set is chosen."""
from collections import Counter, defaultdict
from fractions import Fraction
from .archive import check
from .mechanics import (TARGET, FIX, OPER, DUE, DAY, fitting, width_use,
                        ticket_price, ceil, select)


def ratio(n,d):
    return [n,d] if d>0 else None


def qtile(vals,percent):
    return sorted(vals)[ceil(len(vals)*percent,100)-1]


def min_required(items,threshold):
    if not items:
        return None
    return min(ceil(threshold*v,n) for n,v in items if n>0)


def capacity(items,v,widths):
    """Unlimited clones. Sum of positive income cannot exceed capacity times its best density."""
    valid=[t for t in items if fitting(t,v)]
    if not valid:
        return dict(admissible=0,netCeiling=0,workedCeiling=-OPER,chargeCeiling=0,
                    binding="NO_FIT",minOrders=None,minMassG=None,minVolume=None,minArea=None,
                    minRawCharge=None,capacityA=False,capacityWorked=False,capacityPostTarget=False)
    target=v.fee+TARGET
    n=ceil(target,max(t.net for t in valid))
    dim={"mass":(v.mass,[t.g for t in valid]),"cube":(v.volume,[t.v for t in valid]),
         "floor":(v.area,[t.area for t in valid]),"time":(DUE-FIX,[t.sec for t in valid])}
    dim.update({f"width{k}":((v.length-250)*k,[width_use(t,v,k) for t in valid]) for k in widths})
    arrays={"net":[t.net for t in valid],"work":[max(0,t.worked) for t in valid],
            "charge":[t.rawQ for t in valid]}
    caps={k:{} for k in arrays}
    for name,(limit,use) in dim.items():
        if min(use)==0:
            continue
        for label,values in arrays.items():
            caps[label][name]=max(z*limit//u for z,u in zip(values,use,strict=True))
    a=min(caps["net"].values())
    worked=min(caps["work"].values())-OPER
    raw=min(caps["charge"].values())
    req=lambda key:min_required([(t.net,getattr(t,key)) for t in valid],target)
    return dict(admissible=len(valid),netCeiling=a,workedCeiling=worked,chargeCeiling=raw,
        binding=min(caps["net"],key=caps["net"].get),minOrders=n,minMassG=req("g"),minVolume=req("v"),
        minArea=req("area"),minRawCharge=req("rawQ"),capacityA=a>=target,
        capacityWorked=worked>=v.fee and a>=target,capacityPostTarget=worked>=target and a>=target)


def whole_mix(items,v):
    """Continuous scaling of day-zero composition. Rounding at display is not physical packing."""
    net=sum(t.net for t in items)
    target=v.fee+TARGET
    n=len(items)
    work=sum(t.worked for t in items)
    g=sum(t.g for t in items)
    vol=sum(t.v for t in items)
    area=sum(t.area for t in items)
    raw=sum(t.rawQ for t in items)
    sec=sum(t.sec for t in items)
    scales=dict(mass=(v.mass,g),volume=(v.volume,vol),area=(v.area,area),seconds=(DUE-FIX,sec))
    capacity=min((Fraction(net*x,y) for x,y in scales.values() if y),default=None)
    upper=capacity.numerator//capacity.denominator if capacity is not None else None
    return dict(count=n,net=net,workPotential=work,packedG=g,packedV=vol,area=area,q=raw,
        meanNeed=ratio(target*n,net),needGross=ratio(target*g,net),needCube=ratio(target*vol,net),
        needArea=ratio(target*area,net),needCharge=ratio(target*raw,net),
        slotParityCount=ratio(v.fee*n,sum(t.rawPrice for t in items)),
        netCapacity=upper,netCapacityPass=upper>=target if upper is not None else None,
        needPost=ratio(n*(target+OPER),work),needNonnegativeWork=ratio(n*(v.fee+OPER),work),
        minRevenueMultiplier=ratio(target*capacity.denominator,capacity.numerator) if capacity else None,
        meanRounded=ceil(target*n,net) if net else None)


def cadence(road,v,step,days=30):
    check(type(step) is int and step>0,"cadence")
    if road is None:
        return dict(days=step,holdSec=None,fleetMinimum=None,slots=None,maxWithTwo=None)
    check(road>=0,"time")
    # Optimistic lower bound: zero load, no waiting, one terminal. Equality at release is allowed.
    sec=FIX+max(v.turn,2*road+415)
    slots=days//step
    cycle=ceil(sec,DAY*step)
    return dict(days=step,holdSec=sec,fleetMinimum=cycle,slots=slots,
                maxWithTwo=min(slots,v.quantity*(slots//cycle)+min(v.quantity,slots%cycle)))


def scenario_audit(d,tickets,vehicles):
    areas={p:row["code"] for row in d["network"] for p in row["points"]}
    locations=[x["code"] for x in d["network"]]+list(areas)
    buckets=defaultdict(Counter)
    roads=defaultdict(set)
    labels=d["labels"]
    for x,(_,idx) in zip(d["history/EXT"],d["model"]["stream"],strict=True):
        j=idx%1399
        a=labels[j]
        for key in (x["point"],x["lane"]):
            roads[key].add(x["roadProxyS"])
            row=buckets[key,x["day"]]
            row.update(dict(all=1,net=x["net"],registered=int(a["registered"])))
            for code in d["design"]["pools"]:
                if select(a,code,x["first"]):
                    t=tickets[j]
                    row[code]+=1
                    row[code+"Net"]+=t.net
                    row[code+"G"]+=t.g
                    row[code+"V"]+=t.v
                    row[code+"Q"]+=t.rawQ
                    row[code+"Price"]+=t.rawPrice
    for i in range(30):
        for line in d["network"]:
            check(buckets[line["code"],i]==sum((buckets[p,i] for p in line["points"]),Counter()),"daily total")
    rows=[]
    daily=[]
    matrix=[]
    fields=["all","net","registered"]+[k+s for k in d["design"]["pools"] for s in ("","Net","G","V","Q","Price")]
    for code in locations:
        group=[buckets[code,i] for i in range(30)]
        daily.extend(dict(location=code,day=i+1,**{k:g[k] for k in fields}) for i,g in enumerate(group))
        pt=code in areas
        check(not pt or len(roads[code])<=1,"road labels")
        entry=dict(location=code,level="stop" if pt else "lane",samples=group[0]["all"],net=group[0]["net"],
                   firstRegistered=group[0]["registered"],events=sum(y["all"] for y in group),
                   roadLo=min(roads[code],default=None),roadHi=max(roads[code],default=None))
        for pool in d["design"]["pools"]:
            counts=[g[pool] for g in group]
            values=[g[pool+"Net"] for g in group]
            entry[pool]=dict(initial=counts[0],initialNet=values[0],flow=sum(counts),net=sum(values),
                active=sum(n>0 for n in counts),min=min(counts),p10=qtile(counts,10),p50=qtile(counts,50),
                p90=qtile(counts,90),max=max(counts),maxRevenue=max(values),
                totalG=sum(g[pool+"G"] for g in group),totalV=sum(g[pool+"V"] for g in group),
                totalQ=sum(g[pool+"Q"] for g in group))
            items=[t for j,t in tickets.items() if t.stop.startswith(code) and select(labels[j],pool)]
            check(len(items)==counts[0] and sum(t.net for t in items)==values[0],"day-zero mix")
            for v in vehicles:
                cap=capacity(items,v,d["design"]["widthChecks"])
                mix=whole_mix(items,v)
                timing=[]
                for step in d["design"]["headwayDays"]:
                    r=cadence(entry["roadLo"],v,step)
                    target=v.fee+TARGET
                    r.update(observationSlots=30//step,
                        observationEnough=sum(values)>=target*(30//step) if items else None,
                        needAverageNet=ratio(target,step),
                        shareOfDevNet=ratio(target*30,step*sum(values)),
                        devSufficient=sum(values)*step>=target*30 if items else None,
                        needAverageOrders=ratio(target*len(items),step*sum(t.net for t in items)))
                    timing.append(r)
                matrix.append(dict(location=code,pool=pool,length=v.length,fee=v.fee,
                    mix=mix,capacity=cap,cadence=timing,daysOver=sum(z>=v.fee+TARGET for z in values),
                    pairsOver=sum(a+b>=v.fee+TARGET for a,b in zip(values[::2],values[1::2]))))
        rows.append(entry)
    facts={k:sum(z[k]["flow"] for z in rows[:12]) for k in d["design"]["pools"]}
    check([facts[k] for k in ("S1","S","B")]==[3697,5712,18932] and
          sum(z["MATCH1"]["initial"] for z in rows[:12])==52,"population")
    return dict(locations=rows,flows=facts,matrix=matrix),daily


def billing_examples(rate,vehicles):
    check(rate==[753730100000,32905377],"tariff")
    lines=[]
    for volumes in ([2500]*37+[3050],[1000]*18+[4000]*19+[1550]):
        g=[900000]*37+[1420000]
        v=[q*1000000 for q in volumes]
        lines.append(dict(g=sum(g),v=sum(v),n=len(g),
              charge=sum(max(w*3200,z) for w,z in zip(g,v,strict=True)),
              listFen=sum(ticket_price(z,w,rate) for w,z in zip(g,v,strict=True))))
    check(lines[0]["listFen"]<vehicles[-1].fee<lines[1]["listFen"],"charge example")
    return dict(artificial=lines,tariffs=[dict(length=v.length,fee=v.fee,threshold=v.fee+TARGET,
                qParity=ratio(v.fee*rate[1],rate[0]),minNetPerT=ratio((v.fee+TARGET)*1000000,v.mass),
                minNetPerM3=ratio((v.fee+TARGET)*10**9,v.volume),
                minNetPerM2=ratio((v.fee+TARGET)*10**6,v.area)) for v in vehicles])
