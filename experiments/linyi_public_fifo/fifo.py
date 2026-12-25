"""One deterministic, irrevocable first-in first-out check, no solver or search tree."""
from collections import defaultdict
from math import prod

from .inputs import DAY, Order, require


def columns(group, kinds, vehicle):
    members = defaultdict(list)
    for job in group:
        for k, n in job.demand.items():
            members[k].extend((job.number, k, u) for u in range(1, n + 1))
    stack = []
    for k in sorted(members):
        t = kinds[k]
        footprint = t.length * t.width
        # Same type means identical fragility, support, height and orientation.
        pair = 2 * t.height <= vehicle.height and t.mass100 * 100000 <= footprint * t.bearing7
        step = 2 if pair else 1
        for j in range(0, len(members[k]), step):
            stack.append((k, members[k][j:j + step]))
    # The stable sort retains the arrival order inside a type.
    stack.sort(key=lambda p: (-prod(kinds[p[0]][:2]), -max(kinds[p[0]][:2]), p[0]))
    return stack


def place(stack, kinds, truck):
    """An integer position scan. Each row at one x is a bit mask of occupied y cells."""
    occupied = [0] * truck.length
    placed = []
    for k, members in stack:
        l, w, h = kinds[k][:3]
        found = False
        for x in range(truck.length):
            for y in range(truck.width):
                for a, b in ((l, w), (w, l)):
                    if x + a > truck.length or y + b > truck.width:
                        continue
                    mask = ((1 << b) - 1) << y
                    if any(occupied[u] & mask for u in range(x, x + a)):
                        continue
                    for u in range(x, x + a):
                        occupied[u] |= mask
                    for layer, ref in enumerate(members):
                        # [order, type, serial within order and type, x, y, z, dx, dy, dz]
                        placed.append([*ref, x, y, layer * h, a, b, h])
                    found = True
                    break
                if found:
                    break
            if found:
                break
        if not found:
            return None
    return placed


def try_load(group, kinds, truck, *, screen_midlines=False):
    stack = columns(group, kinds, truck)
    stats = dict(boxes=sum(len(v) for _, v in stack), columns=len(stack),
                 cross=sum(len(v) == 2 and v[0][0] != v[1][0] for _, v in stack),
                 floor=sum(prod(kinds[k][:2]) for k, _ in stack),
                 mass100=sum(kinds[k].mass100 * len(v) for k, v in stack),
                 volume=sum(prod(kinds[k][:3]) * len(v) for k, v in stack))
    if stats["mass100"] > truck.payload100:
        return "MASS", stats, None
    if stats["volume"] > prod(truck[:3]):
        return "VOLUME", stats, None
    span_width = span_length = 0
    for k, members in stack:
        l, w, h = kinds[k][:3]
        options = [(a, b) for a, b in ((l, w), (w, l)) if a <= truck.length and b <= truck.width]
        if not options or h * len(members) > truck.height:
            return "DIMENSION", stats, None
        if screen_midlines:
            if min(a for a, b in options) * 2 > truck.length:
                span_width += min(b for a, b in options)
            if min(b for a, b in options) * 2 > truck.width:
                span_length += min(a for a, b in options)
    if screen_midlines:
        stats.update(required_width=span_width, required_length=span_length)
    if stats["floor"] > truck.length * truck.width:
        return "FLOOR", stats, None
    if span_width > truck.width or span_length > truck.length:
        return "MIDLINE", stats, None
    actual = place(stack, kinds, truck)
    return ("PLACED" if actual is not None else "UNRESOLVED"), stats, actual


def audit_customers(case):
    report = []
    for i, q in sorted(case.customers.items()):
        result, stats, boxes = try_load([Order(i, 0, q)], case.kinds, case.vehicle, screen_midlines=True)
        report.append(dict(order=i, reason=result, stats=stats, placement=boxes))
    return report


def decide(ready, now, available, previous, kinds, vehicle, clock):
    """The caller exposes no future times, full case, file name or future customers."""
    if not ready or not available:
        return None, dict(reason="EMPTY" if not ready else "NO_BUDGET", attempts=0)
    check_in = now + clock["response"] + clock["gate"]
    dock = max(previous, check_in)
    accepted = None
    n = 0
    for j, job in enumerate(ready, 1):
        n += sum(job.demand.values())
        group = ready[:j]
        leave = dock + clock["work"] + n * clock["each"]
        if leave > min(g.scan for g in group) + clock["due"]:
            return accepted, dict(reason="DEADLINE", order=job.number, attempts=j)
        reason, stats, layout = try_load(group, kinds, vehicle)
        if layout is None:
            return accepted, dict(reason=reason, order=job.number, attempts=j, stats=stats)
        accepted = dict(orders=[g.number for g in group], call=now, gate_end=check_in, dock=dock,
                        exit=leave, stats=stats, placement=layout)
    return accepted, dict(reason="ALL_READY", attempts=len(ready))


def replay(case, scans, days, clock):
    """A local empty start at 00:00. Only the observer controls the end of the record."""
    require(len(scans) == len(case.customers) and scans == sorted(scans), "clock order")
    remaining = case.count
    trips, events, waiting = [], [], []
    seen = 0
    last_exit = 0
    for now in range(0, days * DAY + clock["due"], clock["step"]):
        while seen < len(scans) and scans[seen] <= now:
            waiting.append(Order(seen + 1, scans[seen], case.customers[seen + 1]))
            seen += 1
        ready = [q for q in waiting if q.scan + clock["ready"] <= now]
        trip, stop = decide(ready, now, remaining, last_exit, case.kinds, case.vehicle, clock)
        event = dict(t=now, seen=seen, queue=[q.number for q in waiting], ready=[q.number for q in ready],
                     budget_before=remaining, trip=None, stop=stop)
        if trip:
            remaining -= 1
            trips.append(trip)
            last_exit = trip["exit"]
            event["trip"] = len(trips)
            waiting = waiting[len(trip["orders"]):]
        events.append(event)
    require(seen == len(scans), "incomplete observation")
    dispatch = {i: (n, t["exit"]) for n, t in enumerate(trips, 1) for i in t["orders"]}
    ledger = []
    for i, scan in enumerate(scans, 1):
        trip, leave = dispatch.get(i, (None, None))
        ledger.append(dict(order=i, scan=scan, ready=scan + clock["ready"], due=scan + clock["due"],
                           trip=trip, exit=leave, boxes=case.ledger[i][0]))
    return dict(events=events, trips=trips, ledger=ledger, remaining=remaining)
