"""Cent-by-cent reconciliation. Fictitious cross-cells only attribute the two observed totals."""
from collections import Counter, defaultdict
from .atoms import DAY, DUE, COSTS, TIMES, need, wait, buy, totals, split2

ROW = ("qty","grams","cube","net","gross","paidS",*COSTS[:6])
BRIDGE = ("tickets","pieces","net","packing","price","paidS","preWait","readyWait","postWait",
          "grams2","cube2","extraG","extraV","preS","readyS","postS","exitS","slower","faster",
          "same","differentCut","longBefore","longAfter","lateBefore","lateAfter","packCount")


def check_ticket(row, i, p, rate):
    a,u,s,r,c,h,x = [row[k] for k in ("arrival","unload","scan","ready","call","handover","exit")]
    v,g,n = row["book"]
    need(row["i"]==i and row["base"]==p["id"] and row["point"]==p["stop"] and
         row["net"]==p["netFreightFen"] and row["gross"]==p["freightFen"] and
         [row["qty"],row["grams"],row["cube"]]==[p["pieces"],p["weightG"],p["declaredMm3"]] and
         n==1 and row["price"]==buy(v,g,rate) and row["transfer"]==2000, "ticket identity")
    need(row["day"]==a//DAY and 0<=a<=u<=s<=r<=c<h<=x and
         h==c+row["work"] and row["cutoff"]==(h//14400+1)*14400==x-7200
         and row["trip"]==-1 and row["limit"]==s+DUE and row["late"]==(x>s+DUE) and
         row["penalty"] is None and not row["safetyCertified"], "clock chain")
    intervals = (u-a,c-r,x-h)
    need([row[k] for k in TIMES]==[wait(v) for v in intervals], "ticket wait")
    return intervals


def row_delta(e, l, a, b, rate, units):
    v,g,_=e["book"]
    w,h,_=l["book"]
    gram2,vol2=split2(e["price"],buy(v,h,rate),buy(w,g,rate),l["price"])
    raw = {k:l[k]-e[k] for k in ("packing","price","paidS",*TIMES)}
    pre, ready, post = [y-x for x,y in zip(a,b)]
    diff = l["exit"]-e["exit"]
    return dict(tickets=1, pieces=e["qty"], net=e["net"],**raw, grams2=gram2,
                cube2=vol2, extraG=h-g, extraV=w-v, preS=pre, readyS=ready, postS=post,
                exitS=diff,slower=int(diff>0),faster=int(diff<0),same=int(diff==0),
                differentCut=int(e["cutoff"]!=l["cutoff"]),
                longBefore=int(e["exit"]-e["arrival"]>DUE),longAfter=int(l["exit"]-l["arrival"]>DUE),
                lateBefore=int(e["late"]),lateAfter=int(l["late"]),packCount=units)


def floor_fee(price, work, fixed=12000):
    need(price>=0 and work>0 and fixed>=0, "carrier fee")
    return max(0, fixed+90+2*work-price)


def buses_for(rows,buses,alternative):
    seen=set()
    cross=Counter()
    for n,b in enumerate(buses):
        ids=b["ids"]
        need(ids and n==b["bus"] and len(set(ids))==len(ids) and seen.isdisjoint(ids), "bus identity")
        seen.update(ids)
        cargo=[rows[i] for i in ids]
        p=sum(x["price"] for x in cargo)
        work=sum(x["work"] for x in cargo)
        q=sum(alternative[i]["price"] for i in ids)
        need(p==b["purchase"] and 12090+2*work==b["extra"] and b["vehicleWait"]==12000 and
             b["topup"]==floor_fee(p,work) and all(z["bus"]==n and z["cutoff"]==b["cut"] and
             z["exit"]==b["departure"] for z in cargo), "carrier identities")
        cross.update(topup=b["topup"],topup60=floor_fee(p,work,6000),topup0=floor_fee(p,work,0),
           repriced=floor_fee(q,work),one=int(len(ids)==1),binding=int(b["topup"]>0),service=2*work,
           buy=p,extra=b["extra"],needPrior=int(b["requiredPrior"]>0),vehicle=12000)
    need(seen==set(range(len(rows))), "uncovered tickets")
    return dict(cross)


def arm(rows,buses,alt,prior):
    z=totals(rows,ROW)
    c=buses_for(rows,buses,alt)
    last=max(30*DAY,max(x["handover"] for x in rows))
    shifts=(last+28799)//28800
    z.update(n=len(rows),prepared=sum(x["prepared"] for x in rows),buses=len(buses),**c,
             lastLocal=last,shifts=shifts,salary=shifts*28800*29)
    need(c["buy"]==z["price"] and z["paidS"]<=z["salary"],"supplier purchase")
    cost=sum(z[k] for k in COSTS)
    profit=z["net"]-cost
    z.update(cost=cost,profit=profit,directOnly=profit+z["salary"]-z["paidS"],
             noPost=profit+z["postWait"],noTicketWait=profit+sum(z[k] for k in TIMES),
             profit60=profit+z["topup"]-z["topup60"],profit0=profit+z["topup"]-z["topup0"],
             noWait=profit+sum(z[k] for k in TIMES)+z["topup"]-z["topup0"])
    f=prior["finance"]
    need(all(f["costs"][k]==z[k] for k in COSTS) and f["revenue"]==z["net"] and
         all(z[k]==f[k] for k in ("profit","cost","shifts","lastLocal","directOnly"))
         and prior["n"]==len(rows) and prior["own"]==0 and f["actualProfit"] is None,"prior ledger")
    return z


def reconcile(ext,local,ext_buses,local_buses,model,ps,rate,previous):
    group=defaultdict(Counter)
    day=defaultdict(Counter)
    points=defaultdict(Counter)
    seen=set()
    for i,(e,l,(arrival,k)) in enumerate(zip(ext,local,model["stream"],strict=True)):
        j=k%len(ps)
        p,t=ps[j],model["templates"][j]
        a=check_ticket(e,i,p,rate)
        b=check_ticket(l,i,p,rate)
        key=(e["day"],j)
        need(e["arrival"]==l["arrival"]==arrival and e["order"]==l["order"] and
             e["first"]==l["first"]==(key not in seen)==(k<len(ps)) and
             not e["prepared"] and not e["packing"] and e["book"]==p["raw"] and
             l["prepared"]==(l["first"] and t["eligible"]), "cohort alignment")
        seen.add(key)
        prepared=l["prepared"]
        if prepared:
            need(l["book"]==p["packed"] and l["packing"]==t["pack"] and
                 l["paidS"]-l["work"]==t["paid"], "prepared ticket")
        else:
            need(l["book"]==e["book"] and l["paidS"]==e["paidS"] and l["packing"]==0, "unchanged ticket")
        d=row_delta(e,l,a,b,rate,len(p["units"]) if prepared else 0)
        for key in (("all","prepared",p["kind"]) if prepared else ("all","others")):
            group[key].update(d)
        day[e["day"]].update(d)
        points[e["point"]].update(d)
    x=arm(ext,ext_buses,local,previous["EXT"])
    y=arm(local,local_buses,ext,previous["LOCAL"])
    delta={k:y[k]-x[k] for k in x}
    price2,group2=split2(x["topup"],x["repriced"],y["repriced"],y["topup"])
    for k in BRIDGE:
        need(group["prepared"][k]+group["others"][k]==group["all"][k]==sum(z[k] for z in day.values())
             ==sum(z[k] for z in points.values()), "unbalanced strata")
    need(all(delta[k]==0 for k in ("n","qty","grams","cube","gross","net","transfer")) and
         all(delta[k]==group["all"][k] for k in ("packing","price","paidS",*TIMES)) and
         sum(delta[k] for k in COSTS)==delta["cost"]==-delta["profit"] and
         y["prepared"]==group["prepared"]["tickets"] and len(day)==30, "ledger residual")
    proof=dict(grams2=group["all"]["grams2"],cube2=group["all"]["cube2"],price2=price2,
               group2=group2,topupExtGroupLocalPrice=x["repriced"],topupLocalGroupExtPrice=y["repriced"])
    need(sum(proof[k] for k in ("grams2","cube2","price2","group2"))==
         2*(delta["price"]+delta["topup"]), "half-fen residual")
    return dict(ext=x,local=y,delta=delta,attribution=proof,strata=dict(group),
                daily=[dict(day=d+1,**day[d]) for d in sorted(day)],
                points=[dict(point=d,**points[d]) for d in sorted(points)],residual=0)


def witness_keys(report):
    fields = ("n buses prepared qty grams cube net gross paidS packing transfer preWait readyWait "
              "postWait price topup topup60 topup0 lastLocal shifts salary cost profit directOnly "
              "noPost noWait noTicketWait profit60 profit0").split()
    values={name+"_"+k:report[name][k] for name in ("ext","local") for k in fields}
    values.update(profitDelta=report["delta"]["profit"],costDelta=report["delta"]["cost"],**report["attribution"])
    values.update({s+"_"+k:report["strata"][s][k] for s in ("prepared","others") for k in TIMES})
    return values
