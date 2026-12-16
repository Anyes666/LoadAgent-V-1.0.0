"""D1. Unique-source, one-wave industrial cargo. No order or revenue selection."""
from collections import Counter
from copy import deepcopy
from math import prod
from .archive import check,DESIGN
from . import flow,pack
from experiments.linyi_continuous import loading

DAY=86400
OFFSET=14400
WIDTH=1100
CASES=[("OUT","外购服务","rect",False,False),("ONE","同点方底","square",True,False),
       ("RECT","同线原底","rect",True,True),("SQ","同线方底","square",True,True)]
DAYS=(1,7,14,30)

def unique(stream,bills):
    """Arrival order only. The full demand and time stamps are retained."""
    check(Counter(s["base"] for s in stream if s["day"]==0)==Counter({b["id"]:1 for b in bills}),
          "exactly one copy of every template on day 1")
    lookup={b["id"]:i for i,b in enumerate(bills)}
    last=-1
    seen=set()
    for s in stream:
        day=s["arrival_s"]//DAY
        check(day==s["day"] and s["arrival_s"]>=last,"stream order")
        last=s["arrival_s"]
        key=(day,s["base"])
        yield [s["arrival_s"],lookup[s["base"]]+(len(bills) if key in seen else 0)]
        seen.add(key)

def proposal(origin,square,truck):
    b=deepcopy(origin)
    enter=bool(b["bulk"] and b["kind"] in ("FRAME","SKID") and b["weightG"]>450000*b["pieces"])
    b["bulk"]=enter
    b["reviewStatus"]="HOLD" if b["hard"] else "NO_PHYSICAL_RECORD"
    b["gateAssumption"]="FACTORY_AND_RESTRAINT_PASS" if enter else "PROVIDER_ACCEPTS_OR_PENDING"
    if enter:
        check(not b["hard"] and b["solo"] and len(b["units"])==b["pieces"],"invalid candidate")
        if square:
            # Same registered piece quantities. This is an alternative factory package, never a resize operation.
            mm3=pack.ceil(b["declaredMm3"],b["pieces"])
            h=5*pack.ceil(mm3,5*WIDTH*WIDTH)
            b["recipe"].update(mm=[WIDTH,WIDTH,h],grid=[1,1,1],maxPieces=1,
                topProhibited=True,maxTopG=0)
            for u in b["units"]:
                u.update(mm=[WIDTH,WIDTH,h+b["recipe"]["baseMm"]],articleMm=[WIDTH,WIDTH,h],
                         grid=[1,1,1])
            b["area"]=sum(prod(u["mm"][:2]) for u in b["units"])
            b["packed"]=[sum(prod(u["mm"]) for u in b["units"]),sum(u["grossG"] for u in b["units"]),1]
        b["factoryBase"]="SQUARE" if square else "RECT"
        b["recipe"].update(maxTopG=0,topProhibited=True)
        pack.verify(b)
        b["solo"]=loading.plan([b],truck) is not None
        b["bulk"]=b["solo"]
    return b

def copies(bills,shape,truck):
    raw=[proposal(b,shape=="square",truck) for b in bills]
    # Second half has no access to the same-day tender. It remains in the service denominator.
    return raw+[dict(b,bulk=False,gateAssumption="REPEAT_EXTERNAL_ONLY") for b in raw]

def planning(bills,legacy,params):
    """Order counts from historic 3 weeks only, work content from the observed one-day template mix."""
    days=[n for wk in params["weekly_counts"] for n in wk]
    check(len(days)==21 and min(days)>0,"history")
    horizon=pack.ceil(len(bills)*max(days)*len(days),sum(days))
    current=flow.rows(bills,True)
    roles,stock,loads=Counter(),Counter(),[0,0,0]
    for plan in current:
        for job in plan["jobs"]:
            for role in job["roles"]:roles[role]+=job["seconds"]
        stock.update(plan["stock"])
        for i,count in enumerate(plan["book"]):loads[i]+=count
    def peak(time,num=1):
        return pack.ceil(time*horizon*100,num*len(bills)*DESIGN["utilization_pct"])
    after=deepcopy({k:legacy[k] for k in ["pools","stock","limits"]})
    for who,qty in roles.items():after["pools"][who]=max(after["pools"][who],peak(qty,DAY))
    for k,qty in stock.items():after["stock"][k]=max(after["stock"][k],peak(qty,DAY//flow.STOCK))
    after["limits"]["HAND"]=[max(prior,peak(x,DAY//flow.WINDOW))
              for prior,x in zip(after["limits"]["HAND"],loads,strict=True)]
    return dict(peakDay=horizon,days=days,anchorN=len(bills),roles=roles,stock=stock,load=loads,after=after)

def build(origin,bills,stream,fleet,params):
    truck,=[f for f in fleet if f["code"]=="HIRED_17500"]
    check(truck["cost_fen"]==905353 and truck["quantity"]==2 and truck["response_s"]==7200 and
          truck["turn_s"]==172800,"fleet drift")
    mapping=list(unique(stream,bills))
    variants={k:copies(bills,k,truck) for k in ("rect","square")}
    check([[x["id"] for x in a if x["bulk"]] for a in variants.values()][0]==
          [x["id"] for x in variants["square"] if x["bulk"]],"changed tender cohort")
    legacy=origin["scenarios"][0]
    plans={k:planning(rows[:len(bills)],legacy,params) for k,rows in variants.items()}
    settings=deepcopy(plans["rect"]["after"])
    settings["limits"]["HAND"]=[max(a,b) for a,b in zip(settings["limits"]["HAND"],
                                       plans["square"]["after"]["limits"]["HAND"],strict=True)]
    cases=[]
    for ident,name,key,full,group in CASES:
        x=variants[key]
        load=[dict({j:b[j] for j in ("stop","lane","pieces","kind","hard","netFreightFen")},
                   units=b["units"] if b["bulk"] else [],clearance=b["gateAssumption"]) for b in x]
        c=dict(id=ident,name=name,shape=key,full=full,corridor=group,**settings,
                plans=flow.rows(x,full),templates=load)
        cases.append(c)
    rules=dict(origin["rules"],decision=DAY,offset=OFFSET,age=0)
    cfg=dict(truck=truck,stream=mapping,scenarios=cases,rules=rules,templates=cases[0]["templates"])
    return cfg,variants,dict(sizing=plans,installed=settings,truck=truck,
       fullEligible=sum(t["bulk"] for t in variants["rect"]),
       summary={k:pack.profile([x for x in group if x["bulk"]]) for k,group in variants.items()})

def window(data,d):
    check(d in DAYS,"D1 duration")
    return dict(data,stream=[x for x in data["stream"] if x[0]<d*DAY],horizon=d*DAY,
                scenarios=[s for s in data["scenarios"] if d==1 or s["id"]!="ONE"])
