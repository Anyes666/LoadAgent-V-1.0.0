"""Post-run queue bounds from a sealed transcript pool, with no new packing calls."""
from collections import Counter
from functools import lru_cache
from math import prod

from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout


def legal_groups(n, head, tail):
    """The outstanding sequence is [head] + [tail..n]. Return groups by size."""
    remain = (head, *range(tail,n+1))
    for m in range(1,len(remain)+1):
        rows = []
        prefix = remain[:m]
        stop = n+1 if m == len(remain) else remain[m]
        rows.append((prefix,(stop,stop+1)))
        if m < len(remain):
            for j in range(1,m):
                group = prefix[:j]+prefix[j+1:]+(stop,)
                rows.append((group,(prefix[j],stop+1)))
        yield rows


def _requirements(case):
    l, w, height, _ = case.vehicle
    for k, (a,b,h,mass,fragile,bearing) in case.kinds.items():
        opts = [(x,y) for x,y in ((a,b),(b,a)) if x <= l and y <= w and h <= height]
        if not opts:
            yield k,None
        else:
            x,y = min(t[0] for t in opts), min(t[1] for t in opts)
            stack = 2 if 2*h <= height and a*b*bearing >= 100000*mass else 1
            yield k,(stack,a*b,y if 2*x > l else 0,x if 2*y > w else 0)


def metrics(case):
    specs = dict(_requirements(case))
    l,w,_,cap = case.vehicle
    limits = (cap,prod(case.vehicle[:3]),l*w,w,l)

    def measure(group):
        mass = volume = floor = wide = long = 0
        counts = Counter()
        for i in group:
            mass += case.ledger[i][1]
            volume += case.ledger[i][2]
            counts.update(case.customers[i])
        for k,n in counts.items():
            if specs[k] is None:
                return None
            stack,base,y,x = specs[k]
            q = (n+stack-1)//stack
            floor += q*base
            wide += q*y
            long += q*x
        return (mass, volume, floor, wide, long)
    return measure,limits


def exact_queue_bounds(case, scans, days, clock, observed):
    """Return a lower bound under favorable geometry and an upper witness under relaxed timing."""
    n = len(scans)
    require(set(case.ledger) == set(range(1,n+1)) and list(scans) == sorted(scans), "invalid schedule")
    c = clock
    step = c["step"]
    fixed = c["response"]+c["gate"]+c["work"]
    duration = lambda group:fixed+c["each"]*sum(case.ledger[i][0] for i in group)
    require(duration(case.ledger) <= step, "cannot ignore dock overlap")
    horizon = len(range(0,days*DAY+c["due"],step))
    measure,lim = metrics(case)
    def capacities(group):
        req = measure(group)
        if req is None:
            return None
        return [(v+u-1)//u for v,u in zip(req,lim)]
    def feasible(group):
        demand = capacities(group)
        if demand is None or max(demand) > 1:
            return False
        return observed.get(group, "UNSEEN") != "INFEASIBLE"
    def times(i):
        a = scans[i-1]
        return ((a+c["ready"]+step-1)//step,
                min(horizon-1,(a+c["due"]-duration([i]))//step))
    windows = {i:times(i) for i in case.ledger}
    bad = [i for i in case.ledger if not feasible((i,))]
    no_slot = [i for i,(a,b) in windows.items() if a>b]
    global_bound = capacities(case.ledger)
    conflicts = []
    if not bad and not no_slot:
        for start in sorted({a for a,b in windows.values()}):
            for end in sorted({b for a,b in windows.values() if b>=start}):
                group = tuple(i for i,(a,b) in windows.items() if a>=start and b<=end)
                need = max(capacities(group))
                if need > min(case.count,end-start+1):
                    conflicts.append((start,end,need,min(case.count,end-start+1),group))

    @lru_cache(None)
    def edges(head,tail):
        opts = []
        for row in legal_groups(n, head, tail):
            keep = False
            for group,nxt in row:
                a = windows[group[-1]][0]
                b = min(horizon-1,(scans[head-1]+c["due"]-duration(group))//step)
                if a<=b and feasible(group):
                    keep = True
                    opts.append((a,b,group,nxt,observed.get(group) == "PLACED"))
            if not keep:
                break
        return tuple(opts)

    def min_trips(require_certificate):
        if n == 0:
            return 0, [], 0
        start,finish = (1,2),(n+1,n+2)
        layer = {start:0}
        visited = 0
        back = {}
        for used in range(1,min(case.count,n,horizon)+1):
            other = {}
            for state,available in layer.items():
                visited += 1
                for a,b,group,nxt,proved in edges(*state):
                    if require_certificate and not proved:
                        continue
                    k = max(a,available)
                    if k <= b and k+1 < other.get(nxt,horizon+1):
                        other[nxt] = k+1
                        back[used,nxt] = (state,group,k)
            if finish in other:
                path = []
                last = finish
                for depth in range(used,0,-1):
                    last,items,slot = back[depth,last]
                    path.append(dict(slot=slot, tickets=list(items)))
                require(last == start, "invalid path start")
                return used, path[::-1], visited
            if not other:
                break
            layer = other
        return None, [], visited

    conflict = "NONE"
    low = high = None
    lower_path, upper_path = [], []
    visited = [0,0]
    if bad:
        conflict = "SINGLE_TICKET"
    elif no_slot:
        conflict = "NO_SLOT"
    elif conflicts:
        conflict = "WINDOW_OR_QUOTA"
    else:
        low,lower_path,visited[0] = min_trips(False)
        if low is None:
            conflict = "QUEUE"
        else:
            high,upper_path,visited[1] = min_trips(True)
    if low is not None:
        require(low >= max(global_bound) and (high is None or low <= high), "inconsistent envelopes")
    return dict(lower=low, upper=high, conflict=conflict, global_components=global_bound,
                impossible_tickets=bad, no_slot=no_slot, quota=case.count, visited=visited,
                window_conflict=conflicts[0] if conflicts else None,
                optimistic_path=lower_path, certified_path=upper_path)


def verify_path(case,scans,days,c,path,proofs):
    """Direct queue and calendar validation for every upper witness."""
    remaining = list(range(1,len(scans)+1))
    start = free = 0
    require(len(path) <= case.count, "vehicle limit")
    for step in path:
        tickets,k = step["tickets"],step["slot"]
        require(k>=start and k*c["step"] < days*DAY+c["due"] and tickets
                and tickets[0] == remaining[0] and tickets == sorted(set(tickets))
                and set(tickets) <= set(remaining[:len(tickets)+1]), "queue rule")
        t = k*c["step"]
        require(all(scans[i-1]+c["ready"]<=t for i in tickets), "not prepared")
        check_layout(case,tickets,proofs[tuple(tickets)])
        free = (max(free,t+c["response"]+c["gate"])+c["work"]+
                c["each"]*sum(case.ledger[i][0] for i in tickets))
        require(all(free<=scans[i-1]+c["due"] for i in tickets), "late in upper bound")
        start = k+1
        remaining = [i for i in remaining if i not in tickets]
    require(not remaining, "incomplete upper bound")
