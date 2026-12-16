"""Descriptive follow-up confined to the surviving stop and original EXT orders, no plans."""
from collections import defaultdict,Counter
from .boundary import (LOOK,TARGET,U,charges,refund_ceiling,traits,measure,count_columns,levels)
from .physical import carton,need
DAY=86400


def slices(width,inflated,k):
    need(min(width,inflated,k)>0,"slice")
    return ((k+1)*inflated-1)//width


def lower(p,r,mode,truck,turned,k):
    """Charge only the guaranteed count of columns at each fixed orientation."""
    width=truck["door_mm"][0]-50
    height=min(truck["mm"][2],truck["door_mm"][1])
    def factor(a,b):
        x,y=(b,a) if turned else (a,b)
        return (x+50)*width*slices(width,y+50,k)//k
    if carton(r["gate"],mode["box"]):
        return factor(*p["units"][0]["articleMm"][:2])
    groups=defaultdict(list)
    for u in p["units"]:
        groups[tuple(u["mm"][:2])].append(u)
    out=0
    for (a,b),group in groups.items():
        layers=mode["layers"] if not p["recipe"]["topProhibited"] and p["kind"] in ("BUNDLE","LOOSE") else 1
        out+=factor(a,b)*count_columns(group,height,layers,mode["topG"])
    return out


def verify_bounds(items,rules,truck):
    """Direct summation independent of the main prefix pass; also used on the smaller pools."""
    cost,area=rules
    length=truck["mm"][0]-250
    width=truck["door_mm"][0]-50
    bound=[sum(max(z[h],0) for _,_,z,_ in items) for h in range(4)]
    def restrict(x,w):
        for i in range(4):
            if x>=U*bound[i]:
                continue
            # Negative residuals can never increase the sum over a subset.
            value=x+sum(max(0,z[i]*U-a) for (_,_,z,_),a in zip(items,w))
            bound[i]=min(bound[i],value//U)
    for mg,mv in cost:
        restrict(mg*truck["payload_g"]+mv*truck["limit_mm3"],[mg*g+mv*v for g,v,z,spaces in items])
    for b in area:
        restrict(length*width*b,[b*spaces[0] for _,_,z,spaces in items])
    report=[bound.copy()]
    for first in (1,4):
        bound=report[0].copy()
        for k in range(first,first+3):
            for b in area:
                restrict(length*width*b,[b*spaces[k] for _,_,z,spaces in items])
        report.append(bound.copy())
    return report


def masks(pool,ext,jByI,top):
    # Every candidate with this minimum scan second contains at least one of its tied anchors.
    start=min(ext[i]["scan"] for i in pool)
    first=[i for i in pool if ext[i]["scan"]==start]
    call=max(ext[i]["call"] for i in first)
    exit0=max(ext[i]["exit"] for i in first)
    answer={
        "window":pool,
        "first":[i for i in pool if ext[i]["first"]],
        "call":[i for i in pool if ext[i]["scan"]<=call],
        "exit":[i for i in pool if ext[i]["scan"]<=exit0],
        "firstCall":[i for i in pool if ext[i]["first"] and ext[i]["scan"]<=call],
        "without3":[i for i in pool if jByI[i] not in top]}
    for k,j in enumerate(top,1):
        answer["without"+str(k)+"Only"]=[i for i in pool if jByI[i]!=j]
    return answer


def inspect_all(design,ps,model,records,ext,buses,trucks,policy,layerPolicy,remaining):
    modes={z["code"]:z for z in design["scenarios"] if z["code"] in design["areaTests"]}
    fleet={t["mm"][0]:t for t in trucks}
    need({r[0] for r in remaining}=={"STANDARD"} and {r[3] for r in remaining}=={"L04-P01"},"post-hoc scope")
    windows=defaultdict(set)
    for _,k,mm,point,t,*rest in remaining:
        need((mm,t) not in windows[k],"row repeated")
        windows[k].add((mm,t))
    same=all(z==windows["P"] for z in windows.values())
    stop=remaining[0][3]
    cohort={j for j,p in enumerate(ps) if p["stop"]==stop and p["channel"]=="STANDARD"}
    top=sorted(cohort,key=lambda j:(-ps[j]["netFreightFen"],j))[:3]
    ids=[]
    jByI={}
    seen=set()
    for i,x in enumerate(ext):
        j=model["stream"][i][1]%len(ps)
        if j in cohort:
            stamp=(x["arrival"]//DAY,j)
            need((stamp not in seen)==x["first"] and x["point"]==stop,"daily repeat")
            seen.add(stamp)
            ids.append(i)
            jByI[i]=j
    rules=charges(policy,layerPolicy["rates"]["floor"])
    credit=refund_ceiling(ext,buses)
    groups=defaultdict(list)
    for row in remaining:
        groups[row[1],row[2]].append(row)
    totals={}
    details=[]
    for (name,mm),group in groups.items():
        truck=fleet[mm]
        mode=modes[name]
        counter=Counter()
        preset={}
        for j in cohort:
            p,r=ps[j],records[j]
            val=traits(p,r,model["templates"][j],mode["box"])
            spaces=[measure(p,r,mode,min(truck["mm"][2],truck["door_mm"][1]))]
            spaces.extend(lower(p,r,mode,truck,d,k) for d in (False,True) for k in (1,2,3))
            preset[j]=val,spaces
        entered={}
        for i in ids:
            (g,v,a,ch,job),spaces=preset[jByI[i]]
            c=credit[i]+sum(ext[i][k] for k in ("transfer","preWait","readyWait","postWait"))-ch
            entered[i]=(g,v,(a,c,a-job,a+c),spaces)
        cache={}
        for row in group:
            start=row[4]
            pool=[i for i in ids if start<=ext[i]["scan"]<=start+LOOK]
            need(len(pool)==row[6] and min(ext[i]["scan"] for i in pool)==start and
                 max(ext[i]["scan"] for i in pool)==row[5],"window endpoints")
            once=sum(ps[j]["netFreightFen"] for j in set(jByI[i] for i in pool))
            counter["onceA"]+=once>=truck["cost_fen"]+TARGET
            counter["maxOnce"]=max(counter["maxOnce"],once)
            counter["repeat"]+=any(not ext[i]["first"] for i in pool)
            masks_here=masks(pool,ext,jByI,top)
            detail={}
            for mask,subset in masks_here.items():
                key=tuple(subset)
                if key not in cache:
                    cache[key]=verify_bounds([entered[i] for i in subset],rules,truck)
                cols=cache[key]
                if mask=="window":
                    need(cols[0]==row[7:11],"direct recheck of upper bound")
                result=[levels(v,truck["cost_fen"]) for v in cols]
                for testName,metrics in zip(("base","fixed","rotated"),result):
                    counter[mask+"_"+testName]+=int(metrics[3])
                counter[mask+"_A"]+=int(result[0][0])
                detail[mask]=[len(subset),*[m[-2] for m in result]]
            details.append(dict(mm=mm,mode=name,start=start,uniqueNet=once,conditions=detail))
        need(counter["window_base"]==len(group),"survivors")
        totals[name,mm]=dict(mode=name,mm=mm,opportunities=len(group),**counter)
    samples=[dict(rank=k,net=ps[j]["netFreightFen"],kind=ps[j]["kind"],gate=records[j]["gate"],
                  units=len(ps[j]["units"]),topProhibited=ps[j]["recipe"]["topProhibited"]) for k,j in enumerate(top,1)]
    times=sorted({t for mm,t in windows["P"]})
    summary=dict(point=stop,templates=len(cohort),net=sum(ps[j]["netFreightFen"] for j in cohort),
                 three=samples,common=same,pointClocks=len(times),repeatedChecks=len(remaining),
                 arrivalExamples=len(ids),sourceDays=sorted({t//DAY+1 for t in times}),
                 dailyCounts=dict(sorted(Counter(str(t//DAY+1) for t in times).items())),
                 rows=list(totals.values()),provenTrips=None)
    return summary,details
