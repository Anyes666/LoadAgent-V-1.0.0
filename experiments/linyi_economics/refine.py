"""Post-hoc checks for necessary windows. No vehicle or lot is chosen."""
from collections import defaultdict
from itertools import product
from math import prod
from .atoms import need, wait, TARGET, stage, DAY
from .necessary import (SCALE, MIN_COST, MIN_TRIP, LOOK, charges, terms, upper,
                         fee_limit, bridge_assets, sweep)

FIXED = MIN_COST+2*415
MARKS = ("time","packed","worked","single","triple")


def low_cost(total, number, lowest):
    """Every ticket has nonnegative contribution after unavoidable waiting."""
    ticket = wait(MIN_TRIP)
    need(number>0 and total>=number*lowest and lowest>=ticket, "subset certificate")
    return total-number*ticket-FIXED


def work(p,t,normal,model,rate):
    # Use existing anonymous units, no change of material recipe or shape.
    n=len(p["units"])
    v=sum(prod(u["mm"]) for u in p["units"])
    g=sum(u["grossG"] for u in p["units"])
    load=sum(sum(u["times"][k] for k in ("POSITION","PRESENT","LOAD")) for u in p["units"])
    need([v,g,1]==p["packed"] and n>0 and load>0 and p["channel"]=="STANDARD","unit facts")
    roles=set(model["rules"]["roles"])
    base=sum(x["seconds"]*len(roles.intersection(x["roles"])) for x in normal["jobs"]
             if x["op"] in ("UNLOAD","SCAN","DWS","REVIEW"))
    paid=base+30+30*p["intakeN"]+2*(120+30*p["pieces"]+30*n)+35*n
    material=rate[{"BUNDLE":"TOTE","SKID":"SKID","FRAME":"SKID","LOOSE":"LOOSE"}[p["kind"]]]*n
    if t["eligible"]:
        need([t[k] for k in ("paid","pack","load","v","g")]==[paid,material,load,v,g],"old rule drift")
    burden=paid+material+4*load+wait(MIN_TRIP+load)+6000*load//3600
    return g,v,burden


def variable(ps,model,pack,trucks,prices,area_rates,floor_area):
    unique={min(t["mm"][2],t["door_mm"][1]):t for t in trucks}
    out={}
    for j,(p,t,norm) in enumerate(zip(ps,model["templates"],model["plain"][:len(ps)],strict=True)):
        if p["channel"]!="STANDARD":
            continue
        g,v,cost=work(p,t,norm,model,pack)
        net=t["net"]
        before=net-wait(MIN_TRIP)
        after=net-cost
        x=[max(0,b*SCALE-a*gg-c*vv) for b,gg,vv in
           ((before,p["weightG"],p["declaredMm3"]),(net,g,v),(after,g,v)) for a,c in prices]
        for h,truck in unique.items():
            floor=floor_area(p,truck,1,0)
            allowance=floor_area(p,truck,3,120000)
            need(0<allowance<=floor==p["area"],"area relationship")
            x.extend(max(0,after*SCALE-b*a) for b in (floor,allowance) for a in area_rates)
        out[j]=x
    return list(unique),out


def check_one_day(ext,model,ps,first):
    pool=[x for x in ext if x["arrival"]<DAY and x["point"]==first["bestPoint"] and
          first["bestClock"]<=x["scan"]<=first["bestClock"]+LOOK and
          ps[model["stream"][x["i"]][1]]["channel"]=="STANDARD"]
    values=[x["net"] for x in pool]
    whole=sum(values)
    n=len(values)
    need(n==first["bestSize"] and whole==first["bestNet"] and first["jointPass"]==1,
         "not the original window")
    cap=low_cost(whole,n,min(values))-first["fee"]
    return dict(point=first["bestPoint"],n=n,net=whole,minTicket=min(values),rawG=sum(x["grams"] for x in pool),
          rawV=sum(x["cube"] for x in pool),fee=first["fee"],target=TARGET,
          perTicket=wait(MIN_TRIP),gate=wait(45,6000),dock=wait(415,6000),labor=4*415,
          leftBefore=whole-first["fee"]-TARGET,fixed=FIXED,margin=cap,leftAfter=cap-TARGET)


def capacity(values,block,caps):
    return min(values[block+i]+x for i,x in enumerate(caps))//SCALE


def assess(prev,ext,buses,ps,model,org,trucks,spec,pack,floor_rates,floor_area):
    need(FIXED==2427 and all(type(x) is int and x>0 for x in floor_rates),"fixed accounting")
    prices=charges(spec)
    ar=[1000*x for x in floor_rates]
    heights,values=variable(ps,model,pack,trucks,prices,ar,floor_area)
    need(len(values)==640,"scope")
    p=len(prices)
    a=len(ar)
    config=[]
    for t in trucks:
        length,width,height=t["mm"]
        caps=[u*t["payload_g"]+v*t["limit_mm3"] for u,v in prices]
        off=6*p+2*a*heights.index(min(height,t["door_mm"][1]))
        config.append((length,t["cost_fen"],caps,off,[b*length*width for b in ar]))
    assets=bridge_assets(ext,buses)
    facts=[]
    for x in ext:
        i=x["i"]
        j=model["stream"][i][1]%len(ps)
        if j not in values:
            continue
        s=stage(ps[j],model["templates"][j])
        orig=terms(x["net"],assets[i],x["grams"],x["cube"],prices)
        facts.append((x["day"],x["point"],org[j],spec["admit"].index(s),
                     (x["scan"],i,orig+values[j])))
    rows=[]
    for period,how,idx in product(spec["tests"],spec["groups"],range(4)):
        groups=defaultdict(list)
        for d,stop,src,grade,row in facts:
            if grade<=idx and (period=="REPLAY30" or d==0):
                groups[stop,src if how=="SENDER" else None].append(row)
        table=[dict(period=period,group=how,scope=spec["admit"][idx],length=length,
                     fee=k,prior=0,**{x:0 for x in MARKS},maxMargin={x:None for x in MARKS},
                     atPoints={x:set() for x in MARKS}) for length,k,*_ in config]
        for (stop,_),group in groups.items():
            for _,size,s in sweep(group):
                for record,(_,k,caps,off,fcaps) in zip(table,config):
                    net,cash,both=upper(s,caps)
                    if fee_limit(net,cash,both)<k:
                        continue
                    record["prior"]+=1
                    t=capacity(s,3*p,caps)-FIXED
                    body=capacity(s,4*p,caps)
                    direct=capacity(s,5*p,caps)-FIXED
                    flat=capacity(s,off,fcaps)-FIXED
                    triple=capacity(s,off+a,fcaps)-FIXED
                    need(t<=net and direct<=body and flat<=triple,"upper signs")
                    # All stages apply to the same anchor. Registered caps remain in force.
                    margins=[t,body,min(direct,t),min(direct,t,flat),min(direct,t,triple)]
                    for key,v in zip(MARKS,margins):
                        old=record["maxMargin"][key]
                        record["maxMargin"][key]=v-k if old is None else max(old,v-k)
                        if v>=k+TARGET:
                            record[key]+=1
                            record["atPoints"][key].add(stop)
        for z in table:
            z["atPoints"]={k:sorted(v) for k,v in z["atPoints"].items()}
            old=prev["results"][len(rows)]
            need(z["prior"]==old["jointPass"] and all(z[k]==old[k] for k in
                  ("period","group","scope","length","fee")),"original screening changed")
            need(z["single"]<=z["triple"]<=z["worked"]<=min(z["time"],z["packed"])<=z["prior"],
                 "relaxation order")
            rows.append(z)
    first=next(r for r in prev["results"] if r["period"]=="NEW_DAY" and r["jointPass"])
    return dict(first=check_one_day(ext,model,ps,first),results=rows,posthoc=True,
                fixed=FIXED,persons=4,unchangedApprovals=True)
