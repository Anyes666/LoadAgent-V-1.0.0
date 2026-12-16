"""Explicit one-sided financial certificates, no packing/search. Pure standard library."""
from collections import Counter, defaultdict
from itertools import groupby
from math import prod

if __package__:
    from . import layer, release
else:
    import layer, release

SCALE = 60_000_000  # common denominator for g, mm³, mm² / 6 in integer fen
DAY = 86400
LIMIT = 2 * DAY
TRIP = 2427   # 4*415 + ceil(415*6000/3600) + 45*6000/3600
CASH = 1597   # payroll already paid at origin
COLUMNS = ("ONE", "PAIR60", "PAIR120", "TRIPLE120", "IDEAL2", "IDEAL3")
LAYERS = ((1, 0), (2, 60000), (2, 120000), (3, 120000))


def require(test, why):
    if not test:
        raise ValueError(why)


def variable(t):
    """Floor of stop tariff on variable duration. Ceiling for each ticket's own wait."""
    s = t["load"]
    require(s > 0 and min(t["pack"], t["paid"]) >= 0, "work assumptions")
    return t["pack"] + (200*(2260+s)+3599)//3600 + (6000*s)//3600


def item(p, t, trucks):
    units = p["units"]
    require(units and p["stop"] == t["stop"] and p["netFreightFen"] == t["net"]
            and sum(u["grossG"] for u in units) == t["g"]
            and sum(prod(u["mm"]) for u in units) == t["v"]
            and sum(sum(u["times"][op] for op in ("POSITION","PRESENT","LOAD"))
                    for u in units) == t["load"]
            and min(t["g"], t["v"], p["weightG"], p["declaredMm3"]) > 0, "ticket quantities")
    proj = sum(u["mm"][0]*u["mm"][1] for u in units)
    areas = {}
    for height, truck in trucks.items():
        a = [6*layer.floor_area(p, truck, levels, g) for levels,g in LAYERS] + [3*proj, 2*proj]
        require(a[0] == 6*proj and a[0] >= a[1] >= a[2] >= a[3] >= a[5] > 0
                and a[2] >= a[4], "projection monotonicity")
        areas[height] = a
    net = t["net"]
    return dict(stop=p["stop"], net=net, after=net-variable(t)-4*t["load"]-t["paid"],
                g=t["g"], v=t["v"], grams=p["weightG"], cube=p["declaredMm3"],
                areas=areas, kind=p["kind"], units=len(units))


def audit_bus(rows, buses):
    schedule = {}
    seen = set()
    for b in buses:
        key, ids = b["bus"], b["ids"]
        require(key not in schedule and ids and all(i not in seen and rows[i]["i"]==i
                and rows[i]["bus"]==key and rows[i]["price"] >= 0 and rows[i]["work"]>0
                and rows[i]["trip"]<0 for i in ids) and len(set(ids))==len(ids), "carrier partition")
        seen.update(ids)
        purchase = sum(rows[i]["price"] for i in ids)
        extra = 12090 + 2*sum(rows[i]["work"] for i in ids)
        require(b["purchase"]==purchase and b["extra"]==extra
                and purchase+b["topup"]==max(purchase,extra), "original bus payment")
        schedule[key] = (purchase,extra,len(ids))
    require(seen == set(range(len(rows))), "unbilled rows")
    return schedule


def inventory(ps, model, vehicles, senders, ledgers, buses, spec):
    """Build sufficient, anonymous inputs to reproduce every financial ceiling."""
    require(len(ps)==len(senders)==len(model["templates"])==spec["templates"]
            and len(model["stream"])==spec["orders30"]
            and spec["deadline"]==LIMIT and spec["target"]==300000
            and (model["rules"]["gate"],model["rules"]["dock"])==(45,415), "scope")
    fleet = [t for t in vehicles["templates"] if t["source"]=="CONTRACT"]
    fleet.sort(key=lambda t:t["mm"][0])
    require([t["mm"][0] for t in fleet]==spec["vehicleLengths"]
            and all(t["response_s"]==1800 and t["cost_fen"]>0 for t in fleet), "vehicle scope")
    clearance = {min(t["mm"][2],t["door_mm"][1]):t for t in fleet}
    facts = {j:item(ps[j],t,clearance) for j,t in enumerate(model["templates"]) if t["eligible"]}
    for j,q in facts.items():
        q["sender"]=senders[j]
        require(ps[j]["recipe"]["crossUnitStack"] is False and
                ps[j]["recipe"]["crossOrderStack"] is False, "historical clearance")
    ext, local = ledgers["EXT"], ledgers["LOCAL"]
    schedule = audit_bus(ext,buses)
    seen = set()
    orders = []
    for i, ((arrival,k), e, l) in enumerate(zip(model["stream"],ext,local,strict=True)):
        j=k%len(ps)
        first=k<len(ps)
        key=arrival//DAY,j
        require(first==(key not in seen) and all(
            row["i"]==i and row["first"]==first and row["arrival"]==arrival
            and row["base"]==ps[j]["id"] and row["net"]==ps[j]["netFreightFen"]
            and row["point"]==ps[j]["stop"] and arrival<=row["scan"]<=row["ready"]
            and row["limit"]==row["scan"]+LIMIT for row in (e,l)), "warehouse identity or time")
        seen.add(key)
        if j not in facts:
            continue
        t=model["templates"][j]
        require(not e["prepared"] and e["packing"]==0 and e["transfer"]==2000 and
                (not l["prepared"] or l["paidS"]-l["work"]==t["paid"]), "unavoidable work")
        prior=sum(e[c] for c in ("transfer","packing","preWait","readyWait","postWait"))
        adj = prior-variable(t)-2*t["load"]
        orders.append((i,j,first,e["scan"],l["scan"],e["bus"],e["price"],2*e["work"],adj))
    return facts,fleet,orders,schedule


def by_group(facts,orders,basis,scope):
    groups=defaultdict(list)
    require(basis in ("EXT","LOCAL") and scope in ("ALL","SENDER","FIRST"), "population")
    for row in orders:
        _,j,first,ext,local,*_=row
        if scope=="FIRST" and not first:
            continue
        p=facts[j]
        tag=(p["stop"],p["sender"] if scope=="SENDER" else 0)
        groups[tag].append((ext if basis=="EXT" else local,row))
    for key in sorted(groups):
        yield key,sorted(groups[key])


def windows(timeline):
    """One maximal inclusive 48h window for each distinct right endpoint."""
    left=right=0
    for end,batch in groupby(timeline, key=lambda z:z[0]):
        right+=sum(1 for _ in batch)
        while timeline[left][0]<end-LIMIT:
            left+=1
        yield end,left,right


def tariffs(spec):
    r=spec["rates"]
    linear=[(0,0)]+[(p,0) for p in r["mass"]]+[(0,p) for p in r["volume"]]+list(r["mixed"])
    require(all(type(p) is int and p>=0 for row in linear for p in row)
            and all(type(p) is int and p>0 for p in r["floor"]), "nonnegative rates")
    return [(6000*a,6*b) for a,b in linear], [1000*p for p in r["floor"]]


def dot(g,v,rates):
    return [a*g+b*v for a,b in rates]


def residual(net,charges):
    return [max(0, net*SCALE-q) for q in charges]


def factors(p, rates, prices):
    # Common features for three certificates and a separate block per projection.
    packed=dot(p["g"],p["v"],rates)
    blocks=[residual(p["net"],packed),residual(p["after"],packed),
            residual(p["net"],dot(p["grams"],p["cube"],rates))]
    for a in p["areas"].values():
        for area in a:
            cost=[q*area for q in prices]
            blocks.extend([residual(p["net"],cost),residual(p["after"],cost)])
    return [n for b in blocks for n in b]


def truck_terms(t,rates,prices,heights):
    g,v=t["payload_g"],t["limit_mm3"]
    l,w,h=t["mm"]
    start=3*len(rates)+2*len(prices)*len(COLUMNS)*heights.index(min(h,t["door_mm"][1]))
    return dict(length=l,fee=t["cost_fen"],start=start,caps=dot(g,v,rates),
                floor=[6*l*w*p for p in prices])


def cap(sums,offset,capacity):
    return min(c+sums[offset+i] for i,c in enumerate(capacity))//SCALE


def certify(sums,truck):
    caps,floor=truck["caps"],truck["floor"]
    free = cap(sums,0,caps),cap(sums,len(caps),caps)-TRIP
    outcome={}
    loc=truck["start"]
    for name in COLUMNS:
        outcome[name]=(min(free[0],cap(sums,loc,floor)),
                       min(free[1],cap(sums,loc+len(floor),floor)-TRIP))
        loc+=2*len(floor)
    outcome["FREE"]=free
    outcome["BARE"]=cap(sums,2*len(caps),caps),None
    return outcome


def savings(active, schedule, debits, capacities):
    """Cash delta bound per truck. Round each deduction down; round final limit down."""
    per_bus=defaultdict(list)
    for _,(_,j,_,_,_,bus,p,h,adj) in active:
        per_bus[bus].append((p,h,adj,debits[j]))
    best=[None]*len(capacities)
    for i in range(len(capacities[0])):
        fixed=[cp[i]//SCALE for cp in capacities]
        if i and all(f>=b for f,b in zip(fixed,best,strict=True)):
            continue
        benefit=sum(release.upper(schedule[key],[(p,h,a-c[i]) for p,h,a,c in rows])
                    for key,rows in per_bus.items())
        for k,f in enumerate(fixed):
            v=f+benefit
            if best[k] is None or v<best[k]:
                best[k]=v
    return [n-CASH for n in best]


def enumerate_windows(data,spec,basis,scope):
    facts,fleet,orders,schedule=data
    rates,prices=tariffs(spec)
    coeff={j:factors(p,rates,prices) for j,p in facts.items()}
    charge={j:[a//SCALE for a in dot(p["g"],p["v"],rates)] for j,p in facts.items()}
    heights=list(next(iter(facts.values()))["areas"])
    require(all(list(p["areas"])==heights for p in facts.values()), "different clearances")
    trucks=[truck_terms(t,rates,prices,heights) for t in fleet]
    caps=[t["caps"] for t in trucks]
    for identity,timeline in by_group(facts,orders,basis,scope):
        sums=[0]*len(next(iter(coeff.values())))
        a=b=0
        for end,left,right in windows(timeline):
            for k in range(b,right):
                val=coeff[timeline[k][1][1]]
                sums=[u+v for u,v in zip(sums,val,strict=True)]
            for k in range(a,left):
                val=coeff[timeline[k][1][1]]
                sums=[u-v for u,v in zip(sums,val,strict=True)]
            a,b=left,right
            bounds=[certify(sums,t) for t in trucks]
            extra=(savings(timeline[left:right],schedule,charge,caps)
                   if basis=="EXT" and scope=="ALL" else None)
            yield identity,end,b-a,bounds,extra


def summarize(data,spec,basis,scope):
    facts,fleet,orders,schedule=data
    nr=0
    lines={}
    stops=defaultdict(set)
    raw=[]
    for t in fleet:
        length=t["mm"][0]
        for side in spec["sides"]:
            lines[length,side]=dict(clock=basis,scope=scope,length=length,side=side,fee=t["cost_fen"],
                maxA=None,maxDirect=None,cover=0,target=0,coverDirect=0,targetDirect=0)
    for group,end,n,upper,extra in enumerate_windows(data,spec,basis,scope):
        nr+=1
        raw.append([*group,end,n,[[*sum(rows.values(),())] for rows in upper],extra])
        for j,(t,vals) in enumerate(zip(fleet,upper,strict=True)):
            length=t["mm"][0]
            fee=t["cost_fen"]
            threshold=fee+spec["target"]
            require(list(vals)==spec["sides"], "table order")
            for side,(a,b) in vals.items():
                row=lines[length,side]
                if row["maxA"] is None or a>row["maxA"]:
                    row["maxA"]=a
                row["cover"]+=a>=fee
                row["target"]+=a>=threshold
                if a>=threshold:
                    stops[length,side].add(group[0])
                if b is not None:
                    require(b<a, "net/direct ordering")
                    if row["maxDirect"] is None or b>row["maxDirect"]:
                        row["maxDirect"]=b
                    row["coverDirect"]+=b>=fee
                    row["targetDirect"]+=b>=threshold
                if side=="FREE" and extra is not None:
                    gain=extra[j]-fee
                    row["gainMax"]=max(gain,row.get("gainMax",gain))
                    row["positive"]=row.get("positive",0)+int(gain>0)
                    row["jointA"]=row.get("jointA",0)+int(a>=threshold and gain>0)
                    row["jointDirect"]=row.get("jointDirect",0)+int(b>=threshold and gain>0)
                    if a>=threshold:
                        row["gainAtA"]=max(gain,row.get("gainAtA",gain))
                        row["directAtA"]=max(b,row.get("directAtA",b))
    for (length,side),r in lines.items():
        r["stops"]=len(stops[length,side])
        r["windows"]=nr
        r["tickets"]=sum(1 for z in orders if scope!="FIRST" or z[2])
        if side=="BARE":
            r["coverDirect"]=r["targetDirect"]=None
    return list(lines.values()),raw


def geometry(data):
    facts,fleet,orders,_=data
    by_kind=Counter(p["kind"] for p in facts.values())
    inventory=dict(templates=len(facts),kinds=dict(by_kind),units=sum(p["units"] for p in facts.values()),
                   singles=sum(p["units"]==1 for p in facts.values()),instances=len(orders),
                   firstCount=sum(r[2] for r in orders),layers=[])
    for h in next(iter(facts.values()))["areas"]:
        for i,side in enumerate(COLUMNS):
            reduced={j for j,p in facts.items() if p["areas"][h][i]<p["areas"][h][0]}
            inventory["layers"].append(dict(clearance=h,side=side,reduced=len(reduced),
                instances=sum(z[1] in reduced for z in orders),
                area6=sum(p["areas"][h][i] for p in facts.values()),
                observedArea6=sum(facts[z[1]]["areas"][h][i] for z in orders)))
    return inventory
