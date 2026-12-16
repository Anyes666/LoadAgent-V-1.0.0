"""Stock and per-cut acceptance are independent of linehaul carrying capacity."""
from collections import defaultdict,Counter
from .shared import DESIGN,ceildiv
from .archive import check

def triple():
    return [0,0,0]

def add(result,q,d=1):
    for j,v in enumerate(q):
        result[j]+=d*v

def pointwise(matrix,limits):
    values=list(matrix)
    return dict(limit=limits,peak=[max([v[i] for v in values],default=0) for i in range(3)],
        overLimit=sum(any(a>b for a,b in zip(z,limits,strict=True)) for z in values),windows=len(values))

def sweep(deltas,limit,end):
    current=triple()
    peak=triple()
    when=triple()
    exposure=triple()
    first=None
    excess=0
    before=0
    for sec in sorted(deltas):
        check(before<=sec<=end,"occupancy clock")
        add(exposure,current,sec-before)
        if any(a>b for a,b in zip(current,limit,strict=True)):
            if first is None:
                first=before
            excess+=sec-before
        add(current,deltas[sec])
        check(min(current)>=0,"stock underflow")
        for j in range(3):
            if current[j]>peak[j]:
                peak[j]=current[j]
                when[j]=sec
        before=sec
    check(before==end and current==triple(),"terminal stock accounting")
    return dict(limit=limit,peak=peak,when=when,firstOver=first,overSeconds=excess,integrals=exposure,
                needs=[max(0,v-u) for v,u in zip(peak,limit,strict=True)],passes=excess==0)

def inspect(tickets,buses,raw,upstream,end):
    # Remaining tickets carry a positive balance up to observation close. No physical release at expiry.
    movements=defaultdict(triple)
    wave=defaultdict(triple)
    four=defaultdict(triple)
    work=Counter()
    stock=triple()
    for t,q in zip(tickets,raw,strict=True):
        assert t["handover"] is not None
        book=t["book"] or [q[4],q[3],1]
        add(movements[t["handover"]],book)
        add(four[(t["handover"]//14400+1)*14400],book)
        if t["exit"] is None:
            add(stock,book)
        else:
            add(movements[t["exit"]],book,-1)
            add(wave[t["cutoff"]],book)
    add(movements[end],stock,-1)
    for v in buses:
        work[v["cut"]]+=v["load"][3]
    service=DESIGN["tenderBeforeS"]-DESIGN["checkDockS"]-DESIGN["gateS"]
    external=upstream["zones"]["EXTERNAL"]
    inv=sweep(movements,external["limit"],end)
    limit=upstream["hand"]["limit"]
    cells=pointwise(four.values(),limit)
    cuts=pointwise(wave.values(),limit)
    return dict(outside=inv,stockAtClose=stock,originalSlots=cells,bookedCuts=cuts,
                lowerLoadingTeams=ceildiv(max(work.values(),default=0),service),workPeriod=service,
                capacityPass=inv["passes"] and cells["overLimit"]==cuts["overLimit"]==0)
