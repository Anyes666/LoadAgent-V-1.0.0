"""Inspect just the single destination which survived the relaxed single-layer tests."""
from collections import defaultdict
from .atoms import need, DAY, TARGET
from .alternate import credits, values, factors, multiply, UNIT, window


def cap_group(items, coeffs, limit):
    if not items:
        return [0]*4
    top=[sum(max(0,row[2][k]) for row in items) for k in range(4)]
    for c in coeffs:
        capacity=multiply(c,limit)
        if all(capacity>=q*UNIT for q in top):
            continue
        terms=[multiply(c,t[1]) for t in items]
        for k in range(4):
            if capacity<top[k]*UNIT:
                top[k]=min(top[k],(capacity+sum(max(0,t[2][k]*UNIT-z) for z,t in zip(terms,items)))//UNIT)
    return top


def rows_for_stop(ps,model,sender,ext,buses,stop):
    ids={j for j,p in enumerate(ps) if p["stop"]==stop and p["channel"]=="STANDARD"}
    payment=credits(ext,buses)
    found=defaultdict(list)
    seen=set()
    for i,(x,(arrival,k)) in enumerate(zip(ext,model["stream"],strict=True)):
        j=k%len(ps)
        if j not in ids:
            continue
        p=ps[j]
        stamp=(arrival//DAY,j)
        need(x["first"]==(stamp not in seen) and p["stop"]==x["point"],"daily origin label")
        seen.add(stamp)
        dim,cash=values(p,x,payment[i])
        length=sum(u["mm"][0]+50 for u in p["units"])
        row=(x["scan"],dim,cash,length,j,x["first"],i)
        found[None].append(row)
        found[sender[j]].append(row)
    return ids,found


def lane(rows,truck,cov,prices,area):
    length,width,_=truck["mm"]
    k=truck["cost_fen"]
    limit=(truck["payload_g"],truck["limit_mm3"],length*width)
    track=(limit[0],limit[1],(length-250)*width)
    result=[]
    for origin,batch in rows.items():
        if (origin is None)!=(cov=="STOP"):
            continue
        batch=sorted(batch,key=lambda x:(x[0],x[6]))
        for start in sorted({r[0] for r in batch}):
            group=[r for r in batch if start<=r[0]<=start+170540]
            raw=cap_group(group,prices+area,limit)
            if not window(raw,k)[3]:
                continue
            first=[x for x in group if x[5]]
            # A source template may occur once per day here, unlike the distinct-template check below.
            distinct={r[4]:r[2][0] for r in group}
            daily=cap_group(first,prices+area,limit)
            def bound(items,upper):
                run=[(r[0],(r[1][0],r[1][1],r[3]*width),r[2]) for r in items]
                return [min(a,b) for a,b in zip(upper,cap_group(run,area,track))]
            line=bound(group,raw)
            daily_line=bound(first,daily)
            result.append(dict(start=start,tickets=len(group),daily=len(first),unique=len(distinct),
                revenueOnce=sum(distinct.values()),replayNet=raw[0],dailyNet=daily[0],linearNet=line[0],
                repeated=len(first)<len(group),once=sum(distinct.values())>=k+TARGET,
                dailyPass=window(daily,k)[3],linePass=window(line,k)[3],
                bothPass=window(daily_line,k)[3],dailyTests=list(window(daily,k)[:4]),
                lineTests=list(window(line,k)[:4])))
    return result


def assess(ps,model,groups,ext,buses,fleet,spec,area_rates,robust):
    cases=[x for x in robust["rows"] if x["shape"]=="ONE" and x["floorZero"]]
    stop="L04-P01"
    need(len(cases)==3 and all(x["scope"]=="STANDARD" and x["points"]==[stop] for x in cases),
         "post-hoc point changed")
    ids,rows=rows_for_stop(ps,model,groups["sender"],ext,buses,stop)
    ranked=sorted(ids,key=lambda i:(-ps[i]["netFreightFen"],i))
    net=sum(ps[i]["netFreightFen"] for i in ids)
    need(len(ids)==28 and net==659400,"original day")
    data=dict(stop=stop,n=len(ids),net=net,strict=sum(model["templates"][j]["eligible"] for j in ids),
              repeat=len(rows[None]),daily=sum(x[5] for x in rows[None]),
              firstThree=sum(ps[j]["netFreightFen"] for j in ranked[:3]),
              topEligible=sum(model["templates"][j]["eligible"] for j in ranked[:3]),
              eligibleAuthority=None,cases=[])
    prices,area=factors(spec,area_rates)
    record=[]
    for c in cases:
        t=next(x for x in fleet if x["mm"][0]==c["length"])
        y=lane(rows,t,c["group"],prices,area)
        need(len(y)==c["floorZero"] and all(r["revenueOnce"]<=net for r in y), "old windows")
        r=dict(length=c["length"],group=c["group"],windows=len(y),
               dailyCount=sum(x["dailyPass"] for x in y),lineCount=sum(x["linePass"] for x in y),
               both=sum(x["bothPass"] for x in y),withRepeat=sum(x["repeated"] for x in y),
               oneCount=sum(x["once"] for x in y),maxOnce=max(x["revenueOnce"] for x in y),
               maxLine=max(x["linearNet"] for x in y),maxFirst=max(x["dailyNet"] for x in y),
               dailyNetPass=sum(x["dailyTests"][0] for x in y),
               lineNetPass=sum(x["lineTests"][0] for x in y),
               required=t["cost_fen"]+TARGET,distinctShort=t["cost_fen"]+TARGET-net)
        need(r["both"]<=min(r["dailyCount"],r["lineCount"]), "relaxation order")
        data["cases"].append(r)
        record.append(dict(length=c["length"],group=c["group"],windows=y))
    return data,record
