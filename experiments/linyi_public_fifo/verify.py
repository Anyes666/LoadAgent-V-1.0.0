"""Rebuild decisions and validate every box. Independent of the dispatch implementation."""
from collections import Counter
from itertools import combinations
from math import prod

from .inputs import DAY, require


def check_layout(case, orders, positions):
    """Direct pairwise 3D test. The producer uses 2D cell masks instead."""
    require(positions and len(set(orders)) == len(orders), "empty or repeated order")
    expected = {(i, k, u) for i in orders for k, n in case.customers[i].items() for u in range(1, n + 1)}
    require(len(positions) == len(expected) and {tuple(p[:3]) for p in positions} == expected, "box identity")
    truck = case.vehicle
    for p in positions:
        require(len(p) == 9 and all(type(v) is int for v in p), "coordinate type")
        t = case.kinds[p[1]]
        require(sorted(p[6:8]) == sorted(t[:2]) and p[8] == t.height, "orientation")
        require(all(0 <= p[3+j] <= truck[j] - p[6+j] for j in range(3)), "boundary")
        if p[5] > 0:
            under = [b for b in positions if b[3:5] == p[3:5] and b[5] == 0 and b[6:8] == p[6:8]
                     and b[8] == p[5] and b[1] == p[1]]
            require(len(under) == 1, "unsupported or mixed stack")
            lower = case.kinds[under[0][1]]
            require(not lower.fragile or t.fragile, "fragile support")
            require(t.mass100 * 10**7 <= lower.bearing7 * p[6] * p[7] * 100, "bearing")
    for a, b in combinations(positions, 2):
        require(any(a[j] + a[j+3] <= b[j] or b[j] + b[j+3] <= a[j] for j in (3, 4, 5)), "overlap")
    require(sum(case.kinds[p[1]].mass100 for p in positions) <= truck.payload100, "payload")
    require(sum(prod(p[6:9]) for p in positions) <= prod(truck[:3]), "volume")


def edge_position(l, w, length, width, floor):
    # The first integer location must touch x=0 or a right edge, then y=0 or a far edge.
    # Any earlier clear cell immediately to the left/below would contradict scan order.
    xs = sorted({0, *(x + a for x, y, a, b in floor)})
    ys = sorted({0, *(y + b for x, y, a, b in floor)})
    for x in xs:
        for y in ys:
            for a, b in [(l, w), (w, l)]:
                if x+a <= length and y+b <= width and all(
                    x+a <= u or u+c <= x or y+b <= v or v+d <= y for u, v, c, d in floor
                ):
                    return x, y, a, b
    return None


def reproduce(case, orders, single=False):
    """Rebuild count bounds from the customer table, then use rectangle edges, not bit masks."""
    n, mass, cube = map(sum, zip(*(case.ledger[i] for i in orders)))
    L, W, H, max_mass = case.vehicle
    stats = dict(boxes=n, mass100=mass, volume=cube, cross=0, columns=0, floor=0)
    r_width = r_length = 0
    size_ok = True
    batches = []
    for k in sorted(case.kinds, key=lambda k: (-prod(case.kinds[k][:2]), -max(case.kinds[k][:2]), k)):
        t = case.kinds[k]
        l, w, h = t[:3]
        ids = [(i, k, j+1) for i in orders for j in range(case.customers[i].get(k, 0))]
        if not ids:
            continue
        two = h <= H//2 and (l*w*t.bearing7)//100000 >= t.mass100
        cols = len(ids) - (len(ids)//2 if two else 0)
        stats["columns"] += cols
        stats["floor"] += l*w*cols
        options = [(x, y) for x, y in {(l, w), (w, l)} if x <= L and y <= W]
        if not options or h > H:
            size_ok = False
        else:
            if all(x > L//2 for x, y in options):
                r_width += cols * min(y for x, y in options)
            if all(y > W//2 for x, y in options):
                r_length += cols * min(x for x, y in options)
        it = iter(ids)
        for base in it:
            upper = next(it, None) if two else None
            if upper and upper[0] != base[0]:
                stats["cross"] += 1
            batches.append((base, upper, t))
    if single and mass <= max_mass and cube <= L*W*H and size_ok:
        stats.update(required_width=r_width, required_length=r_length)
    for reason, limited in (("MASS", mass > max_mass), ("VOLUME", cube > L*W*H),
                            ("DIMENSION", not size_ok), ("FLOOR", stats["floor"] > L*W),
                            ("MIDLINE", single and (r_width > W or r_length > L))):
        if limited:
            return reason, stats, None
    floor, positions = [], []
    for base, upper, kind in batches:
        rectangle = edge_position(*kind[:2], L, W, floor)
        if rectangle is None:
            return "UNRESOLVED", stats, None
        floor.append(rectangle)
        x, y, a, b = rectangle
        positions.append([*base, x, y, 0, a, b, kind.height])
        if upper:
            positions.append([*upper, x, y, kind.height, a, b, kind.height])
    return "PLACED", stats, positions


def verify_negative(case, report, expected):
    require([row["order"] for row in report] == sorted(case.customers), "negative coverage")
    for row in report:
        i = row["order"]
        why, stats, placement = reproduce(case, [i], True)
        require((why, stats, placement) == (row["reason"], row["stats"], row["placement"]), "negative status")
        if placement is not None:
            check_layout(case, [i], placement)
    codes = dict(Counter(x["reason"] for x in report))
    floor = {r["order"]: r["stats"]["floor"] for r in report if r["reason"] == "FLOOR"}
    require(sorted(floor) == expected, "unexpected negative-control results")
    return dict(status_counts=codes, floor_excess_cases=floor,
                checked_orders=len(report), checked_boxes=sum(x["stats"]["boxes"] for x in report),
                placed_boxes=sum(len(x["placement"] or []) for x in report))


def verify_replay(case, scans, days, c, outcome):
    observed, trips, ledger = (outcome[x] for x in ("events", "trips", "ledger"))
    due = {i: s + c["due"] for i, s in enumerate(scans, 1)}
    slots = list(range(0, days * DAY + c["due"], c["step"]))
    require(len(scans) == len(case.customers) == len(ledger), "ledger size")
    require([e["t"] for e in observed] == slots, "observation calendar")
    shipped = {}
    start = 0
    count = attempts = 0
    wait, slack = [], []
    for t, evt in zip(slots, observed):
        known = [i for i, s in enumerate(scans, 1) if s <= t]
        waiting = [i for i in known if i not in shipped]
        ready = sorted([i for i in waiting if scans[i-1] <= t-c["ready"]], key=lambda i: (due[i], i))
        require((evt["seen"], evt["queue"], evt["ready"], evt["budget_before"]) ==
                (len(known), waiting, ready, case.count-count), "future information or capacity")
        choice = []
        if not ready or count >= case.count:
            stop = dict(reason="EMPTY" if not ready else "NO_BUDGET", attempts=0)
        else:
            stop = dict(reason="ALL_READY", attempts=len(ready))
            for j, i in enumerate(ready, 1):
                now = ready[:j]
                n = sum(case.ledger[u][0] for u in now)
                finish = max(start, t+c["response"]+c["gate"]) + c["work"] + c["each"]*n
                if finish > due[ready[0]]:
                    stop = dict(reason="DEADLINE", order=i, attempts=j)
                    break
                why, stats, placement = reproduce(case, now)
                if why != "PLACED":
                    stop = dict(reason=why, order=i, attempts=j, stats=stats)
                    break
                choice, best, coords = now, stats, placement
        require(stop == evt["stop"], "wrong first rejection")
        attempts += stop["attempts"]
        if not choice:
            require(evt["trip"] is None, "unexpected dispatch")
            continue
        require(count < len(trips) and count < case.count and evt["trip"] == count + 1, "vehicle index")
        trip = trips[count]
        count += 1
        require(trip["orders"] == choice and best == trip["stats"], "prefix or totals")
        check_layout(case, choice, trip["placement"])
        require(trip["placement"] == coords, "not the prescribed layout")
        g = t + c["response"] + c["gate"]
        dock = max(g, start)
        start = dock + c["work"] + c["each"]*len(coords)
        require([trip[k] for k in ("call", "gate_end", "dock", "exit")] == [t, g, dock, start], "trip clock")
        require(all(i not in shipped and scans[i-1]+c["ready"] <= t and start <= due[i] for i in choice),
                "late, early or duplicate")
        shipped.update({i: (count, start) for i in choice})
    require(count == len(trips) and case.count - count == outcome["remaining"] >= 0, "dispatch budget")
    left = []
    for i, row in enumerate(ledger, 1):
        n, leave = shipped.get(i, (None, None))
        s = scans[i-1]
        require(row == dict(order=i, scan=s, ready=s+c["ready"], due=due[i], trip=n, exit=leave,
                            boxes=case.ledger[i][0]), "end ledger")
        if n is None:
            left.append(i)
        else:
            wait.append(leave-s)
            slack.append(due[i]-leave)
    loaded = sum(len(t["placement"]) for t in trips)
    require(loaded + sum(case.ledger[i][0] for i in left) == sum(v[0] for v in case.ledger.values()),
            "lost or added boxes")
    return dict(full=not left, trips=count, unused=case.count-count, on_time=len(shipped), late=0,
                unsent=left, boxes_sent=loaded, wait_sum_s=sum(wait), max_wait_s=max(wait, default=None),
                min_slack_s=min(slack, default=None), decision_count=len(observed), trials=attempts,
                reasons=dict(Counter(e["stop"]["reason"] for e in observed)),
                **{k: sum(t["stats"][k] for t in trips) for k in ("floor", "columns", "cross", "mass100", "volume")})
