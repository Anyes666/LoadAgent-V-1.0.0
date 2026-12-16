"""Independent proof reader. Standard library only. Inputs are the archived receipts."""
from bisect import bisect_left, bisect_right
from collections import defaultdict, Counter
from itertools import accumulate
from math import prod
from hashlib import sha256
import gzip
import json


def must(expr,label):
    if not expr:
        raise ValueError(label)


def receipt(points,tariff,used,bus):
    """Fen with 1e7 denominator. Delete on the more expensive of two residual invoices."""
    max_paid=[0]*len(tariff)
    # A bus cannot lose its fixed cost until every prior ticket is withdrawn.
    for key,group in points.items():
        purchase,extra,count=bus[str(key)]
        old=max(purchase,extra)
        if len(group)==1:
            ref,p,h,a=group[0]
            saved=old if count==1 else old-max(purchase-p,extra-h)
            for idx,debit in enumerate(used[ref]):
                max_paid[idx]+=max(0,saved+a-debit)
            continue
        full=len(group)==count
        for idx in range(len(tariff)):
            line=[(p,h,a-used[ref][idx]) for ref,p,h,a in group]
            vals=[]
            for mul in range(5):
                left=mul*(old-purchase)+(4-mul)*(old-extra)
                for p,h,a in line:
                    left+=max(0,mul*p+(4-mul)*h+4*a)
                vals.append(left//4)
            b=min(vals)
            if full:
                b=max(b,old+sum(a for _,_,a in line))
            max_paid[idx]+=b
    return max_paid


def physical(facts,model,ps):
    for key,x in facts.items():
        t=model["templates"][int(key)]
        p=ps[int(key)]
        gross=sum(z["grossG"] for z in p["units"])
        bulk=sum(prod(z["mm"]) for z in p["units"])
        paid=t["paid"]+t["pack"]
        dwell=(2260+t["load"]+17)//18
        after=p["netFreightFen"]-paid-dwell-4*t["load"]-5*t["load"]//3
        area=sum(z["mm"][0]*z["mm"][1] for z in p["units"])
        must(t["eligible"] and x["g"]==t["g"]==gross and x["v"]==t["v"]==bulk and
             x["net"]==p["netFreightFen"] and x["after"]==after and
             x["grams"]==p["weightG"] and x["cube"]==p["declaredMm3"],"template energy")
        for h,v in x["areas"].items():
            must(v[0]==area*6 and v[4:]==[3*area,2*area] and
                all(t>0 and t%6==0 for t in v[:4]) and
                v[0]>=v[1]>=v[2]>=v[3] and v[2]>=v[4] and v[3]>=v[5],"area fractions")
    must(len(facts)==sum(x["eligible"] for x in model["templates"]),"strict cohort")


def trace(source,rows,local,carrier,model,senders):
    facts,_,orders,orig=source
    must(len(rows)==len(local)==len(model["stream"]),"events")
    manifest={}
    partition=[]
    for b in carrier:
        ids=b["ids"]
        partition+=ids
        paid=sum(rows[i]["price"] for i in ids)
        wages=2*sum(rows[i]["work"] for i in ids)+12090
        must((paid,wages)==(b["purchase"],b["extra"]) and
             all(b["bus"]==rows[i]["bus"] for i in ids),"carrier charges")
        manifest[str(b["bus"])]=[paid,wages,len(ids)]
    must(manifest==orig and sorted(partition)==list(range(len(rows))),"carrier coverage")
    inputs=[]
    for i,(ar,k) in enumerate(model["stream"]):
        j=k%len(senders)
        if str(j) not in facts:
            continue
        f=facts[str(j)]
        t=model["templates"][j]
        must(senders[j]==f["sender"] and rows[i]["arrival"]==local[i]["arrival"]==ar and
             rows[i]["point"]==local[i]["point"]==f["stop"] and
             rows[i]["base"]==local[i]["base"] and rows[i]["i"]==local[i]["i"]==i,"common key")
        x=rows[i]
        add=sum(x[name] for name in ("postWait","transfer","preWait","packing","readyWait"))
        s=t["load"]
        a=add-t["pack"]-2*s-5*s//3-(2260+s+17)//18
        inputs.append([i,j,k<len(senders),x["scan"],local[i]["scan"],x["bus"],x["price"],2*x["work"],a])
    must(orders==inputs,"reported scan times or charges")


def readout(rows,spec):
    """Aggregate from raw window evidence. No calls to the producer's summarizer."""
    matrix={}
    l=spec["vehicleLengths"]
    names=spec["sides"]
    for item in rows:
        _,_,_,_,costs,_=item
        must(len(costs)==len(l) and all(len(x)==2*len(names) for x in costs),"shape")
    for j,length in enumerate(l):
        for i,side in enumerate(names):
            a=[x[4][j][2*i] for x in rows]
            b=[x[4][j][2*i+1] for x in rows]
            matrix[length,side]=a,b
    return matrix


def independent(source, spec, screen, fetch):
    facts,vehicles,orders,carrier=source
    prices=spec["rates"]
    # 1e7 scaled fen. 1 元/t = 1e-4 fen/g. 1 元/m3 = 1e-7 fen/mm3.
    scale=10**7
    rates=[(i*1000,0) for i in prices["mass"]]+[(0,j) for j in prices["volume"]]+[
           (a*1000,b) for a,b in prices["mixed"]]+[(0,0)]
    per_unit={}
    debt={}
    for key,f in facts.items():
        q=[f["g"]*x+f["v"]*y for x,y in rates]
        raw=[f["grams"]*x+f["cube"]*y for x,y in rates]
        vals=[max(0,f["net"]*scale-z) for z in q]+[max(0,f["after"]*scale-z) for z in q]
        vals+=[max(0,f["net"]*scale-z) for z in raw]
        per_unit[int(key)]=vals
        debt[int(key)]=[z//scale for z in q]
    caps=[[v["payload_g"]*x+v["limit_mm3"]*y for x,y in rates] for v in vehicles]
    n=len(rates)
    count=points=cash=0
    for basis in spec["clockBasis"]:
        for scope in spec["sets"]:
            code=basis+"_"+scope
            frames=json.loads(gzip.decompress(fetch(code)))
            groups=defaultdict(list)
            for r in orders:
                if scope=="FIRST" and not r[2]:
                    continue
                p=facts[str(r[1])]
                tag=p["stop"],(p["sender"] if scope=="SENDER" else 0)
                groups[tag].append((r[3 if basis=="EXT" else 4],r))
            iterator=iter(frames)
            for key in sorted(groups):
                pool=sorted(groups[key])
                dates=[x[0] for x in pool]
                # Prefix columns, in contrast to the original moving totals.
                prefix=[list(accumulate((per_unit[x[1][1]][j] for x in pool),initial=0))
                        for j in range(3*n)]
                for moment in sorted(set(dates)):
                    a=bisect_left(dates,moment-172800)
                    b=bisect_right(dates,moment)
                    stop,sender,t,num,limits,saved=next(iterator)
                    must((stop,sender,t,num)==(*key,moment,b-a),"window membership")
                    amount=[column[b]-column[a] for column in prefix]
                    if (basis,scope)==("EXT","ALL"):
                        by_bus=defaultdict(list)
                        for _,(_,j,_,_,_,idx,p,h,y) in pool[a:b]:
                            by_bus[idx].append((j,p,h,y))
                        cash_upper=receipt(by_bus,rates,debt,carrier)
                    else:
                        must(saved is None,"cash scope")
                    for i,(v,lim) in enumerate(zip(vehicles,limits,strict=True)):
                        r=caps[i]
                        proof=[min(sum(pair) for pair in zip(r,amount[j*n:(j+1)*n],strict=True))//scale
                               for j in range(3)]
                        must(lim[-4:]==[proof[0],proof[1]-2427,proof[2],None],"gross/direct price bound")
                        must(all(lim[j]<=lim[-4+j%2] for j in range(12)) and all(
                             lim[j]<=lim[j+2]<=lim[j+4]<=lim[j+6] and lim[j+4]<=lim[j+8]<=lim[j+10]
                             and lim[j+6]<=lim[j+10] for j in (0,1)), "non-nested exclusions")
                        if saved is not None:
                            zz=min(q//scale+p for q,p in zip(r,cash_upper,strict=True))-1597
                            must(saved[i]==zz,"carrier cash certificate")
                            cash+=1
                        points+=1
                    count+=1
            must(next(iterator,None) is None and len(frames)==screen["windows"][code]["windows"],"windows")
            values=readout(frames,spec)
            tests=[r for r in screen["results"] if r["clock"]==basis and r["scope"]==scope]
            must(len(tests)==len(values),"table shape")
            for r in tests:
                length=r["length"]
                j=spec["vehicleLengths"].index(length)
                a,b=values.pop((length,r["side"]))
                cost=vehicles[j]["cost_fen"]
                target=cost+300000
                must(r["windows"]==len(frames) and cost==r["fee"] and r["maxA"]==max(a) and
                     r["cover"]==sum(v>=cost for v in a) and r["target"]==sum(v>=target for v in a)
                     and r["stops"]==len({v[0] for v,z in zip(frames,a,strict=True) if z>=target}),"revenue")
                if r["side"]!="BARE":
                    must(r["maxDirect"]==max(b) and r["coverDirect"]==sum(v>=cost for v in b)
                         and r["targetDirect"]==sum(v>=target for v in b),"B*")
                if r["side"]=="FREE" and basis=="EXT" and scope=="ALL":
                    gain=[v[-1][j]-cost for v in frames]
                    good=[i for i,w in enumerate(gain) if w>0]
                    at_a=[i for i,w in enumerate(a) if w>=target]
                    must(max(gain)==r["gainMax"] and len(good)==r["positive"] and
                         r["jointA"]==sum(a[i]>=target for i in good) and
                         r["jointDirect"]==sum(b[i]>=target for i in good) and
                         (not at_a or max(gain[i] for i in at_a)==r["gainAtA"]),"cash linkage")
    return dict(windows=count,vehicleWindows=points,cashWindows=cash,rows=len(screen["results"]),
                independentUnits="1/10000000 fen",derivedProjections="reviewed monotonicity; separately replay layers")
