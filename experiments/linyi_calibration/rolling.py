"""Upper envelopes at every eligible scan time, with basket multiplicities held explicit.
A departure is never constructed. Removing customers or changing prices is not simulated.
"""
from bisect import bisect_right
from collections import Counter, defaultdict, deque
from fractions import Fraction
from itertools import groupby
from operator import itemgetter
import sys
from .archive import Run, DESIGN, check, dump, read
from .evidence import DATA
from . import ceiling

COUNTING=("oneCopy","onePerArrivalDay","replayed")
BUDGET=("single","twiceArea","noArea")

def sweep(events,seconds):
    """Insert all records at t first, expire only records strictly older than t-seconds."""
    fifo=deque()
    n=Counter()
    days=Counter()
    copies=Counter()
    for t,batch in groupby(sorted(events),key=itemgetter(0)):
        while fifo and fifo[0][0] < t-seconds:
            _,j,d=fifo.popleft()
            n[j]-=1
            if not n[j]:
                del n[j]
            days[j,d]-=1
            if not days[j,d]:
                del days[j,d]
                copies[j]-=1
                if not copies[j]:
                    del copies[j]
        for e in batch:
            _,j,d=e
            if not days[j,d]:
                copies[j]+=1
            days[j,d]+=1
            n[j]+=1
            fifo.append(e)
        yield t,(dict.fromkeys(n,1),dict(copies),dict(n))

def curve(priority,counts,items,axis):
    # Integer prefixes of the decreasing value-to-resource ratios, every copy represented.
    x,y,steps=[0],[0],[]
    for key in priority:
        if key not in counts:
            continue
        rate=items[key].fees[0]
        use=items[key].resources[axis]
        x.append(x[-1]+use*counts[key])
        y.append(y[-1]+rate*counts[key])
        steps.append((rate,use))
    def at(cap):
        j=bisect_right(x,cap)-1
        if j==len(steps):
            return y[j]
        rate,use=steps[j]
        return y[j]+(cap-x[j])*rate//use
    return at

def measure(group,items,contracts):
    keys={i for _,i,_ in group}
    priority=[sorted(keys,key=lambda i:Fraction(items[i].fees[0],items[i].resources[k]),
                      reverse=True) for k in range(3)]
    target=DESIGN["target_fen"]
    best=[[None]*3 for _ in COUNTING]
    counts=[[0]*3 for _ in COUNTING]
    events=0
    for at,cases in sweep(group,DESIGN["cutoff_s"]):
        events+=1
        previous=None
        for c,qty in enumerate(cases):
            if c==0 or previous!=qty:
                weight,cube,area=(curve(priority[k],qty,items,k) for k in range(3))
                most=[None]*3
                for (w,v,a),fare in contracts:
                    loose=min(weight(w),cube(v))
                    for j,rev in enumerate((min(loose,area(a)),min(loose,area(a*2)),loose)):
                        val=rev-fare
                        if most[j] is None or val>most[j]:
                            most[j]=val
                previous=qty
            check(most==sorted(most) and (c==0 or all(p<=x for p,x in zip(prior,most))),
                  "upper bound monotonicity")
            prior=most
            for j,m in enumerate(most):
                best[c][j]=m if best[c][j] is None else max(best[c][j],m)
                counts[c][j]+=int(m>=target)
    return events,best,counts

def report(rows,events,trucks):
    items={j:ceiling._demand(v) for j,v in rows.items()}
    lanes=defaultdict(list)
    for t,j,d in events:
        if j in rows:
            lanes[rows[j]["lane"]].append((t,j,d))
    contracts=[(ceiling._limits(t)[1],t["cost_fen"]) for t in trucks]
    checks=[measure(g,items,contracts) for g in lanes.values()]
    table={}
    for c,key in enumerate(COUNTING):
        table[key]={}
        for col,label in enumerate(BUDGET):
            table[key][label]=dict(
                maxFen=max((m[c][col] for _,m,_ in checks),default=None),
                lanesNotRuledOut=sum(n[c][col]>0 for _,_,n in checks),
                eventsNotRuledOut=sum(n[c][col] for _,_,n in checks))
    return dict(templates=len(items),lanes=len(lanes),hits=sum(map(len,lanes.values())),
                scansByLane=sum(n for n,_,_ in checks),bounds=table)

def run(screen,confirm,relax):
    with Run("rolling","rolling "+" ".join((screen,confirm,relax)),
             ["rolling.md","rolling.py","ceiling.py","evidence.py"],screen=screen,confirmation=confirm,
             scope="30_ID_SCANS_FIXED") as r:
        _,v,_=r.source(screen,"screen",["profiles.json","variants.json","model.json"])
        _,w,_=r.source(confirm,"confirmation",["30_ID.json"])
        g,_,_=r.source(relax,"relaxation",["relaxation.json"])
        b,p,_=r.anchor(DATA,["vehicles.json","orders.json"])
        trucks=[t for t in read(b/"vehicles.json")["templates"] if t["source"]=="CONTRACT"]
        raw=read(v/"profiles.json")
        alt=read(v/"variants.json")
        ledger=read(w/"30_ID.json")["ledger"]
        flow=read(v/"model.json")["stream"]
        check(len(ledger)==len(flow)==41334 and len(raw)==1399 and len(trucks)==5,"wrong population")
        events=[]
        seen=set()
        for i,(a,(at,idx),order) in enumerate(zip(ledger,flow,read(p/"orders.json"),strict=True)):
            j=idx%len(raw)
            pair=(at//86400,j)
            check(idx==j+len(raw)*int(pair in seen) and order["base"]==raw[j]["id"] and
                  at==order["arrival_s"] and a["i"]==i and at<=a["scan"]<=a["exit"] and
                  raw[j]["netFreightFen"]==a["net"],
                  "scan or income mismatch")
            seen.add(pair)
            events.append((a["scan"],j,at//86400))
        scenarios=dict(trial={j:x for j,x in enumerate(raw) if x["solo"]},
            noUnresolved={j:x for j,x in enumerate(raw) if x["solo"] and
                          not x["requiresDeclaration"] and x["kind"]!="FORM"},
            square={j:x for j,x in enumerate(alt["square"][:len(raw)]) if x["bulk"]},
            restricted={j:x for j,x in enumerate(alt["restricted"][:len(raw)]) if x["bulk"]})
        results={}
        for key,rows in scenarios.items():
            r.note("Fixed scans "+key)
            res=results[key]=report(rows,events,trucks)
            if key in ("trial","noUnresolved"):
                static=read(g/"relaxation.json")["cases"][key]
                for col,axis in zip(BUDGET,("one","double","unlimited")):
                    check(res["bounds"]["oneCopy"][col]["maxFen"]<=
                          static[axis]["netFreightFen"]["bestMarginUpperFen"],"subset outside upper bound")
        dump(r.out/"rolling.json",dict(scope="30_ID fixed scans incl 48 hours, net minus contract prices",
             cases=results,physicalApproval=False,dispatch=False,optimization=False))
if __name__=="__main__":
    run(*sys.argv[1:])
