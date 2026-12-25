"""Necessary conditions. These computations never assign or route a load."""
from itertools import combinations

from experiments.linyi_single_lane.geometry import area
from experiments.linyi_single_lane.source import check
from .calendar import up


def window(q, step):
    # A single truck with no congestion, no other bills, no other work.
    ready = q["scan"]+1800
    last = q["scan"]+172800-2260-30*q["pieces"]
    return up(ready,step), (last//step)*step


def capacity(start, end, step):
    """Largest possible area is bounded by cycle length, number of long trucks and one call per wave."""
    cycle = up(172800+2290,step)
    slots = max(0,(end-start)//step+1)
    full, extra = divmod(slots,cycle//step)
    total = 4*full+min(4,extra)
    long = 2*full+min(2,extra)
    return dict(start=start,end=end,cycle=cycle,slots=slots,total=total,long_at_most=long,
                max_area=(total-long)*29962500+long*40537500)


def horizon(rows, step):
    group = [q for q in rows if not q["blocks"]]
    first = min(window(q,step)[0] for q in group)
    last = max(window(q,step)[1] for q in group)
    return capacity(first,last,step)


def fifo_conflict(rows, s, cfg):
    """Three large tickets imply one call time, regardless of the layout search."""
    local = cfg["posthoc_fifo_window"]
    start,k = local["first_ordinal"]-1, local["anchor_ordinal"]-1
    forced = [rows[k]]+[rows[i-1] for i in local["later_ordinals"]]
    fleet = s["fleet"][-2:]
    small,big = map(area,fleet)
    check([small,big]==[29962500,40537500], "floor constants")
    check(all(not q["blocks"] and small < q["area"] <= big for q in forced), "long required")
    check(all(a["area"]+b["area"]>big for a,b in combinations(forced,2)), "exclusive long trips")
    step = s["cadence"]
    limits = [window(q,step) for q in forced]
    last_first = max(u for _,u in limits)-up(172800+2290,step)
    check(limits[0][0]==last_first<=limits[0][1] and all(r>last_first for r,_ in limits[1:]),
          "no unique first")
    group = rows[start:k+1]
    first = window(group[0],step)[0]
    check(all(not q["blocks"] and first<=window(q,step)[0]<=last_first for q in group), "queue segment")
    parts = capacity(first,last_first,step)
    required = sum(q["area"] for q in group)
    gap = required-parts["max_area"]
    check(gap>0 and parts["total"]==4, "no certificate")
    # Even with no FIFO, later calls must carry at least this many tickets from the earlier queue.
    size,over = 0,0
    for x in sorted([q["area"] for q in group[:-1]],reverse=True):
        size += x
        over += 1
        if size>=gap:
            break
    return dict(long_windows=[list(z) for z in limits],long_areas=[q["area"] for q in forced],
                forced_call=last_first,segment=parts,n=len(group),required=required,gap=gap,
                earlier_bills_left_at_least=over)


def fixed_constraints(rows, tlist):
    """Necessary vehicle-time overlaps if the exact old manifests and vehicle types are retained."""
    spans = []
    results = []
    for m in (0,1):
        forced = []
        for j,t in enumerate(tlist,1):
            if t["vehicle"][0]!=m:
                continue
            load = [rows[i] for i in t["ids"]]
            work = 2260+sum(30*q["pieces"] for q in load)
            first_call = max(q["scan"] for q in load)+1800
            last_call = min(q["scan"] for q in load)+172800-work
            check(first_call<=last_call, "a load intrinsically late")
            end = first_call+work+172800
            if end>last_call:
                forced.append((last_call,end,j))
        spans += [dict(trip=j,begin=a,end=b,model=m) for a,b,j in forced]
        overlap,t0 = max((sum(a<=t<b for a,b,j in forced),t) for t,_,_ in forced)
        results.append(dict(model=m,required=overlap,at=t0))
    return results,spans


def lower(rows,s):
    """A relaxed vehicle count floor. No assignment is claimed at this number."""
    active = [q for q in rows if not q["blocks"]]
    floor = sum(q["area"] for q in active)
    max_area = max(map(area,s["fleet"][-2:]))
    n = (floor+max_area-1)//max_area
    low = n*min(v["cost_fen"] for v in s["fleet"][-2:])
    gross = sum(q["freight"] for q in rows)
    return dict(floor=floor,n=n,minimum_transport_fen=low,all_freight_fen=gross,
                remaining_before_other_costs_fen=gross-low)
