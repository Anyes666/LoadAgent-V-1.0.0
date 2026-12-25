"""Decision boundary. No future ledger, reference schedule or scoring data are passed to assess()."""
from dataclasses import dataclass
from functools import lru_cache
from math import prod

from experiments.linyi_public_fifo.inputs import Case, require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_joint_check.policy import Ticket, choices
from .minimum import analyze

FIELDS = ("step","ready","due","response","gate","work","each")


@dataclass(frozen=True)
class View:
    slot: int
    vehicle: tuple
    left: int
    clock: dict
    kinds: dict
    orders: tuple


def select(case, scans, clock, slot, history, horizon, *, exact_prefix):
    """A replay adapter. horizon counts slots. Incomplete forecasts are excluded."""
    require(type(slot) is int and slot >= 0 and type(horizon) is int and horizon >= 0,
            "invalid slot or horizon")
    require(type(exact_prefix) is bool and len(history)==slot, "must use only completed slots")
    c = {k:clock[k] for k in FIELDS}
    now = slot*c["step"]
    cutoff = now + (horizon if exact_prefix else 0)*c["step"]
    seen, used = set(), 0
    for t,ev in enumerate(history):
        ids = ev["sent"]
        require(t==ev["slot"] and len(set(ids))==len(ids) and seen.isdisjoint(ids), "invalid history")
        if ids:
            require(ev["exit"] <= (t+1)*c["step"] and all(
                type(i) is int and 1<=i<=len(scans) and scans[i-1]+c["ready"]<=t*c["step"]
                for i in ids),"bad past release")
            used += 1
            seen.update(ids)
    require(used<=case.count, "negative reserve")
    orders = []
    kinds = {}
    for i,scan in enumerate(scans,1):
        if scan>cutoff:
            break
        if i in seen:
            continue
        demand = dict(case.customers[i])
        kinds.update((j,case.kinds[j]) for j in demand)
        orders.append(Ticket(i,scan,demand,*case.ledger[i]))
    view = View(slot,case.vehicle,case.count-used,c,kinds,tuple(orders))
    validate(view)
    return view


def validate(view):
    c = view.clock
    require(type(view.left) is int and view.left>=0 and type(view.slot) is int and view.slot>=0,
            "invalid quota or slot")
    require(set(c)==set(FIELDS) and all(type(c[k]) is int and c[k]>=0 for k in FIELDS)
            and c["step"]>0 and c["due"]>0,"clock")
    require(len(view.vehicle)==4 and all(type(i) is int and i>0 for i in view.vehicle),"truck")
    require(set(view.kinds)=={k for x in view.orders for k in x.demand},"unused cargo")
    prev=when=0
    for t in view.orders:
        require(type(t.number) is int and t.number>prev and type(t.scan) is int and t.scan>=when
                and t.demand and all(type(n) is int and n>0 for n in t.demand.values()),"visible stream")
        values=[sum(t.demand.values()),
                sum(view.kinds[j].mass100*n for j,n in t.demand.items()),
                sum(prod(view.kinds[j][:3])*n for j,n in t.demand.items())]
        require(values==list(t[3:]),"ledger mismatch")
        prev,when=t.number,t.scan
    require(fixed(c)+sum(t.boxes for t in view.orders)*c["each"]<c["step"],"dock overlap")


def fixed(c):
    return c["response"]+c["gate"]+c["work"]


def ready(view):
    return tuple(t for t in view.orders if t.scan+view.clock["ready"]<=view.slot*view.clock["step"])


def manifest(view,ids):
    """Return the visible current jobs after checking head, allowed skip, release and service."""
    if not ids:
        return ()
    require(view.left>0 and all(type(i) is int for i in ids) and tuple(sorted(set(ids)))==tuple(ids),
            "current manifest")
    eligible=ready(view)
    require(eligible and ids[0]==eligible[0].number and set(ids).issubset(
        t.number for t in eligible[:len(ids)+1]),"not ready or invalid head/skip")
    g=tuple(t for t in eligible if t.number in ids)
    c=view.clock
    departure=view.slot*c["step"]+fixed(c)+sum(t.boxes for t in g)*c["each"]
    require(departure<=g[0].scan+c["due"],"late current load")
    return g


def choices_of_size(view,m):
    require(type(m) is int and m>0, "invalid size")
    return [tuple(x.number for x in group) for group in choices(ready(view)) if len(group)==m]


def residual(view,ids,layout):
    """Validate the actual action before taking out even one ticket."""
    validate(view)
    g=manifest(view,ids)
    if g:
        case=Case(view.vehicle,view.left,view.kinds,
                  {t.number:t.demand for t in g},{t.number:t[3:] for t in g})
        require(all(len(q)==9 and all(type(v) is int for v in q) for q in layout),"box identity")
        check_layout(case,list(ids),layout)
    else:
        require(not layout,"waiting with cargo")
    pending=[x for x in view.orders if x.number not in ids]
    kinds={j:view.kinds[j] for t in pending for j in t.demand}
    local=Case(view.vehicle,view.left-int(bool(g)),kinds,
               {j:x.demand.copy() for j,x in enumerate(pending,1)},
               {j:x[3:] for j,x in enumerate(pending,1)})
    return local,tuple(t.scan for t in pending),tuple(x.number for x in pending)


def permitted(case,g):
    """A capacity necessity only, independent of the minimum-car implementation."""
    if sum(case.ledger[i][1] for i in g)>case.vehicle.payload100:
        return False
    if sum(case.ledger[i][2] for i in g)>prod(case.vehicle[:3]):
        return False
    l,w,h,_=case.vehicle
    counts={}
    for i in g:
        for k,n in case.customers[i].items():
            counts[k]=counts.get(k,0)+n
    area=0
    for k,n in counts.items():
        x,y,z,m,_,p=case.kinds[k]
        if min(x,y)>min(l,w) or max(x,y)>max(l,w) or z>h:
            return False
        stack=2*z<=h and x*y*p>=m*100000
        area+=x*y*((n+1)//2 if stack else n)
    return area<=l*w


def partial(case,scans,c,first):
    """Maximum number shippable in the area relaxation without removing unserved tickets."""
    step=c["step"]
    start=tuple(range(1,len(scans)+1))
    @lru_cache(None)
    def options(queue):
        out=[]
        for m in range(1,len(queue)+1):
            found=False
            for skip in (range(m,0,-1) if m<len(queue) else (m,)):
                group=queue[:skip]+queue[skip+1:m+1]
                if not permitted(case,group):
                    continue
                found=True
                lag=fixed(c)+c["each"]*sum(case.ledger[i][0] for i in group)
                first_possible=(scans[group[-1]-1]+c["ready"]+step-1)//step
                last=(scans[group[0]-1]+c["due"]-lag)//step
                rest=tuple(i for i in queue if i not in group)
                out.append((first_possible,last,rest,group))
            if not found:
                break
        return out
    layer={start:(first,())}
    sizes=[0]
    best=(0,())
    for used in range(min(case.count,len(start))):
        nxt={}
        for queue,(k,trace) in layer.items():
            for release,last,other,g in options(queue):
                t=max(k,release)
                if t<=last and (other not in nxt or t+1<nxt[other][0]):
                    nxt[other]=t+1,trace+((t,g),)
        if not nxt:
            break
        layer=nxt
        shortest=min(layer,key=len)
        sent=len(start)-len(shortest)
        sizes.append(sent)
        if sent>best[0]:
            best=sent,layer[shortest][1]
        if not shortest:
            break
    options.cache_clear()
    return dict(max_by_used=sizes, max_sent=best[0],
                relaxed_plan=[[t,list(g)] for t,g in best[1]])


def assess(view,ids=(),layout=()):
    """OPEN never means a vehicle is authorized to depart. Times remain in memory."""
    case,times,order=residual(view,ids,layout)
    answer=analyze(case,times,view.clock,view.slot+1)
    if answer["state"]=="OPEN":
        best=len(order)
        plan=answer["plan"]
    else:
        x=partial(case,times,view.clock,view.slot+1)
        best=x["max_sent"]
        plan=x["relaxed_plan"]
        require(best<len(order),"contradictory bounds")
    return dict(known_left=len(order),quota=case.count,lower_missing=len(order)-best,
                pooled=answer["pooled"],volume=answer["volume"],area=answer["area"],state=answer["state"],
                public_plan=[[k,[order[j-1] for j in g]] for k,g in plan], plan=answer["plan"])
