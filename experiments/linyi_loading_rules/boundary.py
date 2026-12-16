"""Certified necessary conditions under the EXT scan clock. A surviving window is not a trip."""
from bisect import bisect_right
from collections import defaultdict
from itertools import accumulate
from math import prod
from .physical import need,box_attrs,carton

LOOK=172800-1800-45-415
MOVE=75+692+2*415
WORK=MOVE+2*415
TARGET=300000
U=10**7


def ceil(n,k):
    return (n+k-1)//k


def count_columns(items,clearance,layers,above):
    """One bottom size at a time. Each independent relaxation must hold for every real column."""
    heights=sorted(u["mm"][2] for u in items)
    lifts=sorted(u["liftMm"] for u in items)
    masses=sorted(u["grossG"] for u in items)
    a,b=items[0]["mm"][:2]
    need(items and all(u["mm"][:2]==[a,b] for u in items) and min(heights)>0 and
         min(masses)>0 and min(lifts)>=0 and layers in (1,2,3) and above>=0,"column inputs")
    if layers==1 or above==0:
        return len(items)
    limit=3*min(a,b)
    head=min(clearance-lifts[0],limit)
    if heights[-1]>head:
        # The item cannot fit this truck under the ratio and door rules; retain the looser bound.
        return ceil(len(items),layers)
    depth=1
    for i in range(2,min(layers,len(items))+1):
        if sum(heights[:i])<=min(clearance-lifts[i-1],limit) and sum(masses[:i-1])<=above:
            depth=i
    return max(ceil(len(items),depth),ceil(sum(heights),head),sum(g>above for g in masses))


def measure(p,r,mode,clearance):
    if carton(r["gate"],mode["box"]):
        l,w,_=p["units"][0]["articleMm"]
        return (l+50)*(w+50)
    groups=defaultdict(list)
    for u in p["units"]:
        groups[tuple(u["mm"][:2])].append(u)
    allow=not p["recipe"]["topProhibited"] and p["kind"] in ("BUNDLE","LOOSE")
    area=0
    for (a,b),units in groups.items():
        n=count_columns(units,clearance,mode["layers"],mode["topG"]) if allow else len(units)
        area+=n*(a+50)*(b+50)
    return area


def refund_ceiling(ext,buses):
    """Upper bound valid for every subset withdrawn from the original partial purchase."""
    result={}
    for k,b in enumerate(buses):
        ids=b["ids"]
        base={i:max(ext[i]["price"],2*ext[i]["work"]) for i in ids}
        original=max(sum(ext[i]["price"] for i in ids),12090+2*sum(ext[i]["work"] for i in ids))
        need(ids and len(base)==len(ids) and original==b["purchase"]+b["topup"],"old bill")
        extra=max(0,original-sum(base.values()))
        for j,i in enumerate(ids):
            need(i not in result and ext[i]["i"]==i and ext[i]["bus"]==k,"withdrawal id")
            result[i]=base[i]+extra//len(ids)+(j<extra%len(ids))
        need(sum(result[i] for i in ids)>=original,"whole withdrawal")
    need(len(result)==len(ext),"unbilled")
    return result


def traits(p,r,template,pack):
    v,g,material,released=box_attrs(p,r,pack)
    n=len(p["units"])
    sec=sum(sum(z["times"].values()) for z in p["units"])
    paid=75*(p["intakeN"]+1)+(0 if p["auto"] else 212)+240+60*(p["pieces"]+n)+35*n
    if template["eligible"]:
        need((sec,paid)==(template["load"],template["paid"]) and template["net"]==p["netFreightFen"],
             "fixed ticket work")
    need(v>=p["declaredMm3"] and g>=p["weightG"] and paid>=released and sec>0,"credit outside profile")
    expense=material+ceil(2260+sec,18)+5*sec//3
    return g,v,p["netFreightFen"],expense+2*sec,expense+4*sec+paid-released


def charges(spec,rates):
    coeff=[(0,0)]+[(x*1000,0) for x in spec["mass_yuan_t"]]+[(0,y) for y in spec["cube_yuan_m3"]]
    coeff.extend((x*1000,y) for x,y in spec["mixed"])
    floor=[a*1000 for a in rates]
    need(floor and all(type(x) is int and x>=0 for t in coeff for x in t) and
         all(type(x) is int and x>0 for x in floor),"nonnegative coefficients")
    return coeff,floor


def intervals(seconds):
    need(seconds==sorted(seconds),"scan order")
    return [(i,bisect_right(seconds,t+LOOK)) for i,t in enumerate(seconds) if i==0 or seconds[i-1]!=t]


def relax(entries,bounds,prices,capacities):
    """Each price vector supplies a valid integer upper bound on all four financial totals."""
    # entries = [(grams, volume, (net, saving, worked, net+saving)), ...].
    out=[[[None]*4 for _ in bounds] for _ in capacities]
    need(prices and all(a>=0 and b>=0 for a,b in prices),"invalid relaxation")
    for a,b in prices:
        weights=[g*a+v*b for g,v,_ in entries]
        for h in range(4):
            prefix=list(accumulate((max(0,z[h]*U-w) for (_,_,z),w in zip(entries,weights)),initial=0))
            penalty=[prefix[j]-prefix[i] for i,j in bounds]
            for rows,(g,v) in zip(out,capacities):
                budget=g*a+v*b
                for row,value in zip(rows,penalty):
                    cut=(budget+value)//U
                    if row[h] is None or row[h]>cut:
                        row[h]=cut
    return out


def levels(caps,fee):
    a,c,b,ac=caps
    # Strictly positive improvement is at least one fen.
    joint=min(a-TARGET,c-MOVE-1,(ac-TARGET-MOVE-1)//2)
    star=b-WORK
    return (a-fee>=TARGET,c-fee>MOVE,joint>=fee,min(joint,star)>=fee,min(joint,star-TARGET)>=fee,
            a-fee,c-fee-MOVE,star-fee,min(joint,star),min(joint,star-TARGET))

def count(codes,trucks):
    return {(name,t["mm"][0]):dict(mode=name,length=t["mm"][0],fee=t["cost_fen"],
             windows=0,net=0,cheaper=0,pre=0,floorZero=0,floorTarget=0,bestA=None,bestCash=None,bestStar=None,
             jointFee=None,targetFee=None,points=set(),days=set(),active=set())
            for name in codes for t in trucks}


def include(s,caps,stop,start):
    metrics=levels(caps,s["fee"])
    s["windows"]+=1
    for k,v in zip(("net","cheaper","pre","floorZero","floorTarget"),metrics[:5]):
        s[k]+=int(v)
    for k,v in zip(("bestA","bestCash","bestStar","jointFee","targetFee"),metrics[5:]):
        if s[k] is None or s[k]<v:
            s[k]=v
    if metrics[3]:
        s["points"].add(stop)
        s["days"].add(start//86400+1)
        s["active"].add((stop,start//86400+1))
    return metrics


def combine(a,b):
    return [min(x,y) for x,y in zip(a,b,strict=True)]


def matrices(modes,byStop,traitsByBox,areas,price,floors,trucks,selected,scope,raw):
    caps=[(v["payload_g"],v["limit_mm3"]) for v in trucks]
    ceiling=[min(t["mm"][2],t["door_mm"][1]) for t in trucks]
    floorCap=[((t["mm"][0]-250)*(t["door_mm"][0]-50),0) for t in trucks]
    areaPrice=[(a,0) for a in floors]
    codes=["FREE","ONE",*modes]
    accum=count(codes,trucks)
    total=0
    for stop,allItems in sorted(byStop.items()):
        this=sorted(z for z in allItems if z[1] in selected)
        if not this:
            continue
        total+=len(this)
        times=[e[0] for e in this]
        span=intervals(times)
        common={}
        entries={}
        for box,terms in traitsByBox.items():
            line=[]
            for scan,j,credit in this:
                g,v,a,change,job=terms[j]
                saving=credit-change
                line.append((g,v,(a,saving,a-job,a+saving)))
            common[box]=relax(line,span,price,caps)
            entries[box]=line
        for code in codes:
            box=modes[code]["box"] if code in modes else "OLD"
            base=common[box]
            extra={}
            if code!="FREE":
                for h in sorted(set(ceiling)):
                    indices=[k for k,t in enumerate(trucks) if ceiling[k]==h]
                    if code=="ONE":
                        limits=[(prod(trucks[k]["mm"][:2]),0) for k in indices]
                    else:
                        limits=[floorCap[k] for k in indices]
                    weight=areas[code,h]
                    vec=[(weight[j],0,line[2]) for (_,j,_),line in zip(this,entries[box],strict=True)]
                    extra.update(zip(indices,relax(vec,span,areaPrice,limits),strict=True))
            for k,truck in enumerate(trucks):
                mm=truck["mm"][0]
                s=accum[code,mm]
                for n,(lo,hi) in enumerate(span):
                    cap=base[k][n] if code=="FREE" else combine(base[k][n],extra[k][n])
                    tests=include(s,cap,stop,times[lo])
                    if tests[3] and code in modes:
                        raw.append([scope,code,mm,stop,times[lo],times[hi-1],hi-lo,*cap,*tests[-2:]])
    for s in accum.values():
        s["scope"]=scope
        s["tickets"]=total
        s["points"]=sorted(s["points"])
        s["days"]=len(s["days"])
        s["pointDays"]=len(s.pop("active"))
        need(s["floorTarget"]<=s["floorZero"]<=s["pre"]<=min(s["net"],s["cheaper"])<=s["windows"]
             and s["targetFee"]<=s["jointFee"] and (s["jointFee"]>=s["fee"])==bool(s["floorZero"])
             and (s["targetFee"]>=s["fee"])==bool(s["floorTarget"]),"necessary conditions")
    return list(accum.values())


def upper(design,ps,model,records,ext,buses,trucks,policy,layerPolicy,past):
    price,floors=charges(policy,layerPolicy["rates"]["floor"])
    used=refund_ceiling(ext,buses)
    modes={s["code"]:s for s in design["scenarios"] if s["code"] in design["areaTests"]}
    byStop=defaultdict(list)
    strict={j for j,r in enumerate(records) if r["cohort"]=="STRICT"}
    wide={j for j,p in enumerate(ps) if p["channel"]=="STANDARD"}
    need(len(strict)==197 and len(wide)==640 and strict<wide and len(modes)==6,"eligibility")
    for i,(x,(a,j)) in enumerate(zip(ext,model["stream"],strict=True)):
        j%=len(ps)
        if j in wide:
            p=ps[j]
            need(x["arrival"]==a and x["i"]==i and x["point"]==p["stop"] and x["net"]==p["netFreightFen"]
                 and x["limit"]==x["scan"]+172800 and not x["prepared"],"same clock")
            credit=used[i]+sum(x[k] for k in ("transfer","preWait","readyWait","postWait"))
            byStop[x["point"]].append((x["scan"],j,credit))
    table={k:{j:traits(ps[j],records[j],model["templates"][j],k) for j in wide}
           for k in ("OLD","C36","C65")}
    areas={}
    for h in sorted({min(t["mm"][2],t["door_mm"][1]) for t in trucks}):
        areas["ONE",h]={j:sum(prod(z["mm"][:2]) for z in ps[j]["units"]) for j in wide}
        for k,m in modes.items():
            areas[k,h]={j:measure(ps[j],records[j],m,h) for j in wide}
    rows=[]
    raw=[]
    for scope,cohort in (("STRICT",strict),("STANDARD",wide)):
        rows.extend(matrices(modes,byStop,table,areas,price,floors,trucks,cohort,scope,raw))
    checks=0
    for s in rows:
        if s["mode"] in ("ONE","FREE"):
            z=next(r for r in past["rows"] if r["group"]=="STOP" and r["scope"]==s["scope"] and
                   s["mode"]==r["shape"] and r["length"]==s["length"])
            need(all(z[k]==s[k] for k in ("fee","windows","net","cheaper","pre","floorZero","floorTarget",
                                          "bestA","bestCash","bestStar","points")),"prior bounds")
            checks+=1
        elif s["mode"]=="P":
            z=next(r for r in rows if r["scope"]==s["scope"] and r["mode"]=="ONE" and r["length"]==s["length"])
            need(all(s[k]<=z[k] for k in ("floorTarget","floorZero","pre","net","cheaper","jointFee","targetFee")),
                 "clearance should tighten upper bound")
    need(checks==20 and sum(s["floorZero"] for s in rows if s["mode"] in modes)==len(raw),"window record")
    return dict(rows=rows,look=LOOK,work=WORK,move=MOVE,target=TARGET,oldMatches=checks,coefficients=len(price),
                areaPriceCount=len(floors),isPlan=False),raw
