"""Materialize calendars before observing the simulated allocation."""
from collections import Counter, defaultdict
from math import prod
from .archive import Run, dump, read, check, canonical
from .shared import BASE,LAYOUT,DESIGN,DELAY,DEADLINE,ceildiv,warehouse,lock
from . import layout

def unit_key(p, grams, volume, normal):
    channel=p["risk"] if p["channel"]=="ISO" else p["channel"]
    size="L" if grams>normal[0] or volume>normal[1] else "N"
    return "/".join((p["stop"],channel,size))

def quotas(requests, capacity):
    check(requests and all(x>0 for x in capacity[:4]),"invalid supply")
    return max(ceildiv(sum(z[i] for z in requests),capacity[i]) for i in range(4))

def supplies(ps,plans,anchors,trucks,statistics):
    small,large=trucks[17500],trucks[13000]
    # L is the larger quantity available for sale, not the larger vehicle.
    ref=min(anchors,key=lambda z:z["grams"])
    batch=statistics["rates"]["single"]["batch"]
    tg=int(batch["kg"]["q50"]*1000)
    tv=round(batch["m3"]["q50"]*10**9)
    limit=int(batch["tickets"]["q50"])
    secs=DELAY-DESIGN["gateS"]-DESIGN["checkDockS"]
    standard=[small["payload_g"]-tg,small["limit_mm3"]-tv,limit,secs,0]
    volumes=defaultdict(list)
    for i,p in enumerate(ps):
        v,g,_=plans[i]["book"]
        key=unit_key(p,g,v,standard)
        volumes[key].append((g,v,1,plans[i]["jobs"][-1]["seconds"]))
    pools=[]
    for key,book in sorted(volumes.items()):
        big=key.endswith("/L")
        truck=large if big else small
        baseg,basev=(ref["grams"],ref["mm3"]) if big else (tg,tv)
        cap=[truck["payload_g"]-baseg,truck["limit_mm3"]-basev,limit,secs,0]
        pools.append(dict(key=key,cap=cap,quota=quotas(book,cap),oldG=baseg,oldV=basev,
            fee=truck["cost_fen"],model=truck["code"],anchor=None,margin=None,diff=None))
    for a in anchors:
        initial=layout.block(large,a)
        check(layout.place(large,initial,[])["ok"],"invalid original cargo geometry")
        cap=[large["payload_g"]-a["grams"],large["limit_mm3"]-prod(initial["mm"]),limit,secs,initial["xyz"][0]-layout.END]
        pools.append(dict(key=a["stop"]+"/STANDARD/R",cap=cap,quota=1,oldG=a["grams"],oldV=a["mm3"],
            fee=a["fee"],model=large["code"],anchor=a["ref"],preload=initial,second=a["second"],
            margin=a["margin"],diff=a["net"]-a["fee"]))
    return pools,standard

def bookings(ps,plans,ledger,events,orders,stream,pools,standard):
    idx={p["key"]:i for i,p in enumerate(pools)}
    out=[]
    for i,(x,e) in enumerate(zip(ledger,events,strict=True)):
        arrival,j=stream[i]
        p=ps[j%len(ps)]
        plan=plans[j]
        v,g,n=plan["book"]
        route=idx[unit_key(p,g,v,standard)]
        jobs=plan["jobs"]
        seconds=jobs[-1]["seconds"]
        check(jobs[0]["op"]=="UNLOAD" and jobs[1]["op"]=="SCAN" and jobs[-1]["op"]=="HANDOFF"
              and seconds==x["originRelease"]-x["call"] and len(e)==5+len(jobs)
              and e[:5]==[x[k] for k in ("ready","call","exit","trip","slot")] and x["trip"]==-1
              and e[6]+jobs[1]["seconds"]==x["scan"] and e[-1]==x["call"]
              and orders[i]["arrival_s"]==arrival<=e[5]<=x["scan"]<=x["ready"]<=x["call"]<x["originRelease"]
              and x["i"]==i and n==1 and g==x["assignedG"] and x["weightG"]==p["weightG"]
              and x["qty"]==p["pieces"] and orders[i]["base"]==p["id"]
              and x["net"]==p["netFreightFen"] and x["gross"]==p["freightFen"],"warehouse input drift "+str(i))
        rslot=idx.get(p["stop"]+"/STANDARD/R",-1) if layout.eligible(p) else -2
        extra=layout.occupy(p,seconds) if rslot>=0 else (0,0,0,0)
        out.append([x["originRelease"],x["scan"]+DEADLINE,route,g,v,seconds,rslot,*extra])
    return out

def calendars(pools,last):
    cal={}
    for key in ("none","observed","day","paired","reserve"):
        items=[]
        for j,p in enumerate(pools):
            if key=="none" or (key=="observed")!=(p["anchor"] is not None):
                continue
            seconds=[p["second"]] if key=="observed" else DESIGN["departureDailyS"][:1 if key=="day" else 2]
            count=1 if key in ("observed","day") else p["quota"]+int(key=="reserve")
            for t in seconds:
                for departure in range(t,last+1,86400):
                    if departure>=DELAY:
                        items.extend([[departure-DELAY,j]]*count)
        cal[key]=sorted(items)
    return cal

def run():
    with Run("inputs","inputs",[*BASE,*LAYOUT,"inputs.py"],plan=DESIGN) as r:
        lock(r)
        anchors=[a for a in read(r.get(DESIGN["source"],"anchors.json","grounds")) if not a["issues"]]
        def data(name):
            return read(r.frozen("统一实验数据集/"+name+".json"))
        model=data("model")
        ps=data("profiles")
        orders=data("orders")
        trucks={t["mm"][0]:t for t in data("CONT_vehicles")["templates"] if t["source"]=="CONTRACT"}
        rates=read(r.frozen("经营证据/来源/rates.json"))
        plans={s["id"]:s["plans"] for s in model["scenarios"]}
        check(len(orders)==len(model["stream"])==41334 and len(ps)==1399
              and len(set(o["id"] for o in orders))==41334
              and sum(layout.eligible(p) for p in ps)==197,"development cohort")
        pools,standard=supplies(ps,plans["EXT"],anchors,trucks,rates)
        scenarios=[dict(id=key,name=name,arm=arm,calendar=cal) for key,name,arm,cal in DESIGN["scenarios"]]
        design=dict(pools=len(pools)-len(anchors),tiers=dict(Counter(p["key"][-1] for p in pools)),
            normal=standard,slotsPerDay=dict(day=len(pools)-len(anchors),observed=len(anchors),
                paired=2*sum(p["quota"] for p in pools if not p["anchor"]),
                reserve=2*sum(p["quota"]+1 for p in pools if not p["anchor"])),
            nStops=len({p["stop"] for p in ps}),nLanes=len({p["lane"] for p in ps}),windows={})
        dump(r.private/"pools.json",pools)
        for d in DESIGN["windows"]:
            layers={}
            n=sum(o["arrival_s"]<d*86400 for o in orders)
            for arm in ("EXT","ID"):
                ledger,events=warehouse(r,d,arm)
                check(len(ledger)==n,"wrong window")
                layers[arm]=bookings(ps,plans[arm],ledger,events,orders,model["stream"],pools,standard)
            last=max(row[1] for table in layers.values() for row in table)
            cal=calendars(pools,last)
            payload=dict(horizon=d*86400,scenarios=scenarios,layers=layers,caps=[p["cap"] for p in pools],
                         calendars=cal,delay=DELAY,end=last+1,dock=DESIGN["checkDockS"])
            dump(r.private/f"model{d}.json",payload)
            design["windows"][str(d)]=dict(n=n,sha256=canonical(payload),closeS=last+1,
                offers={k:len(v) for k,v in cal.items()},sameClose=all(max(a[1] for a in layer)==last for layer in layers.values()))
            r.note(f"Sealed {d}d / {n} inbound / {len(cal['reserve'])} opportunities")
        dump(r.out/"design.json",design)
if __name__=="__main__":
    run()
