"""Verifiable disjoint interval certificates. Never chooses departure times or loads."""
from collections import defaultdict, Counter
import sys
from .archive import Run, check, dump, read, DESIGN
from .supply import catalog, ceil, DATA

BIN=DESIGN["service_s"]
SLA=DESIGN["cutoff_s"]

def witness(records,dims):
    """Each term is attached to a disjoint interval of slots. Window endpoints inclusive."""
    check(records and all(0<=r<=d and min(w,v)>0 for r,d,w,v in records),"invalid interval")
    n=max(d//BIN for r,d,w,v in records)+1
    added=[[] for _ in range(n)]
    for r,d,w,v in records:
        added[d//BIN].append((r//BIN,w,v))
    q=[0]*n
    vol=[0]*n
    k=[0]*(n+1)
    parent=[None]*(n+1)
    for u in range(n):
        for t,w,v in added[u]:
            q[t]+=w
            vol[t]+=v
        g=m=0
        k[u+1]=k[u]
        for a in range(u,-1,-1):
            g+=q[a]
            m+=vol[a]
            bound=max(ceil(g,dims[0][0]),ceil(m,dims[1][0]))
            if k[a]+bound>k[u+1]:
                k[u+1]=k[a]+bound
                parent[u+1]=(a*BIN,(u+1)*BIN-1,g,m,bound)
    chain=[]
    i=n
    while i:
        if parent[i] is None:
            i-=1
        else:
            chain.append(list(parent[i]))
            i=parent[i][0]//BIN
    check(k[n]==sum(x[-1] for x in chain),"certificate sum")
    return chain[::-1]

def confirm(records,certificate,trucks):
    """Re-read original seconds using a separate non-overlap test, with no time gridding."""
    maxmass=max(t[0] for t in trucks)
    maxvol=max(t[1] for t in trucks)
    n=0
    prev=-1
    counted=0
    for a,b,m,v,q in certificate:
        check(0<=a<=b and a>prev,"overlapping witness")
        prev=b
        must=[(x,y) for r,d,x,y in records if a<=r<=d<=b]
        check(must and sum(x for x,y in must)==m and sum(y for x,y in must)==v,"demand witness")
        check(q==max(-(-m//maxmass),-(-v//maxvol)),"vehicle number")
        counted+=len(must)
        n+=q
    check(0<counted<=len(records),"ticket support")
    return n,counted

def cost(records,starts,dims):
    totals=[sum(x[j] for x in records) for j in (2,3)]
    return max(ceil(a*starts+b*total,den) for (_,lines),total in zip(dims,totals,strict=True)
                   for a,b,den in lines)

def records(data,arm,ledger,segregated):
    groups=defaultdict(list)
    for k,row in enumerate(ledger):
        check(k==row["i"],"order")
        if row["trip"]>=0:
            continue
        j=data["stream"][k][1]
        line=arm["templates"][j]["lane"]
        stage=row["route"] if segregated and row["route"] in ("RISK","SPECIAL") else "GENERAL"
        v,g,n=arm["plans"][j]["book"]
        r,d=row["originRelease"],row["scan"]+SLA
        check(r<=row["exit"]<=d and n==1 and g==row["assignedG"],"departure window")
        groups[(line,stage)].append((r,d,g,v))
    return groups

def test_profile(groups,trucks,ref):
    base=catalog(trucks,0)
    goal=catalog(trucks,DESIGN["target_fen"])
    costs=Counter()
    rows=[]
    for (lane,kind),items in sorted(groups.items()):
        z=witness(items,base)
        lo,forced=confirm(items,z,trucks)
        f=cost(items,lo,base)
        t=cost(items,lo,goal)
        check(t>=f+DESIGN["target_fen"]*lo,
              "target floor")
        costs.update(orders=len(items),forcedTickets=forced,vehiclesAtLeast=lo,intervals=len(z),
                     costFloorFen=f,targetFloorFen=t)
        rows.append(dict(lane=lane,kind=kind,orders=len(items),certificate=z))
    check(costs["orders"]==ref["orders"],"same purchased tickets")
    vals=dict(costs)
    for key in ("cost","target"):
        f=costs[key+"FloorFen"]
        vals[key+"GapToBudgetFen"]=max(0,f-ref["budgetFen"])
        vals[key+"GapToPaymentFen"]=max(0,f-ref["paidFen"])
    return vals,rows

def run(validation,lot,supply):
    args=" ".join([validation,lot,supply])
    with Run("windows","intervals "+args,["intervals.py","intervals.md","supply.py","supply.md","evidence.py"],
             inputs=args,criterion="NECESSITY_ONLY") as r:
        p,v,m=r.source(validation,"validation",["summary.json"])
        _,w,_=r.source(lot,"lots",["model.json"])
        s,_,x=r.source(supply,"supply",["supply.json"])
        f,_,_=r.anchor(DATA,["vehicles.json"])
        check(x["data_hash"][lot]==m["data_hash"][lot]==r.m["data_hash"][lot] and
              x["data_hash"][validation]==r.m["data_hash"][validation],"source")
        data=read(w/"model.json")
        arms={item["id"]:item for item in data["scenarios"]}
        cases=read(p/"summary.json")["cases"]
        fleet=read(f/"vehicles.json")["templates"]
        refs=read(s/"supply.json")["cases"]
        output={}
        for label,case in cases.items():
            if case["id"] not in ("OUT","SQ"):
                continue
            r.note("S3 interval certificate "+label)
            ref=refs[label]
            path=label+".json"
            rows=read(r.pin(path,v/path,m["private_hashes"][path]))["ledger"]
            variants={}
            detail={}
            for regime in ["mixed","segregated"]:
                packed=records(data,arms[case["id"]],rows,regime=="segregated")
                for size,length in (("all",17500),("to13",13000)):
                    trucks=tuple((t["payload_g"],t["limit_mm3"],t["cost_fen"])
                         for t in fleet if t["source"]=="CONTRACT" and t["mm"][0]<=length)
                    code=size+"_"+regime
                    res,cert=test_profile(packed,trucks,ref)
                    for k in ("cost","target"):
                        rhs=ref["profiles"][size][k]["tests"]["segregated" if regime=="segregated" else "departure"]
                        check(res["vehiclesAtLeast"]<=rhs["vehiclesAtLeast"] and
                              res[k+"FloorFen"]<=rhs["salesFloorFen"],"tight schedule check")
                    variants[code]=res
                    detail[code]=cert
            dump(r.private/path,detail,True)
            output[label]=variants
        dump(r.out/"intervals.json",dict(cases=output,bin=BIN,deadline=SLA,operation="NECESSITY_ONLY",
              realTrips=None,schedule=None,optimization=False))

if __name__=="__main__":
    run(*sys.argv[1:])
