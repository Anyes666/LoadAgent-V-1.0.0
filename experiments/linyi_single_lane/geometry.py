"""Necessary bounds are separate from failures of a particular shelf placement."""
from collections import Counter
from math import prod

from experiments.linyi_service import strip
from .source import DAY, check


def area(vehicle):
    return ((vehicle["mm"][0] - 2*strip.END + strip.GAP) *
            (vehicle["door_mm"][0] - strip.GAP))


def footprint(q):
    a, b, _ = q["mm"]
    return (a + strip.GAP)*(b + strip.GAP)*q["pieces"]


def individual(q, v, settings, mode="fixed"):
    """For congruent equal-orientation boxes divide the possible origins into l by w cells.
    No two origins fit the same cell, including with an inter-box gap. Two-layer mode only
    tests a relaxation: same footprint, max two identical pieces per column.
    """
    a, b, h = q["mm"]
    length, _, height = v["mm"]
    door, dh = v["door_mm"]
    gap, end = (0, 0) if mode == "plain" else (strip.GAP, strip.END)
    nx = (length - 2*end + gap)//(a + gap)
    ny = (door - gap)//(b + gap)
    layers = 2 if mode == "two" and 2*h+settings["lift_mm"] <= min(height,dh) else 1
    flags = dict(mass=q["grams"] > v["payload_g"], volume=q["outer"] > v["limit_mm3"],
                 lift=q["grams"] > q["pieces"]*settings["lift"],
                 door=b > door - 2*gap or h+settings["lift_mm"] > min(height,dh), length=nx == 0,
                 grid=q["pieces"] > nx*ny*layers)
    return [k for k, bad in flags.items() if bad]


def static(rows, settings, mode="fixed"):
    fleet = settings["fleet"][-2:]
    large = fleet[-1]
    detail = []
    for q in rows:
        reasons = individual(q, large, settings, mode)
        detail.append(dict(i=q["i"], reasons=reasons,
                           smaller=individual(q, fleet[0], settings, mode)))
    blocked = {d["i"] for d in detail if d["reasons"]}
    summary = dict(failed=len(blocked), smaller=sum(bool(d["smaller"]) for d in detail),
                   flags=Counter(r for d in detail for r in d["reasons"]),
                   grid_only=sum(d["reasons"] == ["grid"] for d in detail),
                   eligible=len(rows)-len(blocked), area=sum(footprint(q) for q in rows),
                   residual_area=sum(footprint(q) for q in rows if q["i"] not in blocked),
                   residual_pieces=sum(q["pieces"] for q in rows if q["i"] not in blocked),
                   blocked_grams=sum(q["grams"] for q in rows if q["i"] in blocked),
                   residual=sum(q["outer"] - q["declared"] for q in rows),
                   basis=Counter(q["basis"] for q in rows))
    return summary, detail


def bound(rows, settings):
    # Optimistic: even the first departure may be instantaneous, ignore all service,
    # mass, packing losses, failures to fit and the single dock.
    first = min(q["scan"] for q in rows)
    last = max(q["scan"] for q in rows) + settings["deadline"]
    fleet = settings["fleet"][-2:]
    limits = [(1 + (last-first)//v["turn_s"])*v["quantity"] for v in fleet]
    total = sum(footprint(q) for q in rows)
    capacity = sum(area(v)*n for v,n in zip(fleet,limits))
    # Local interval necessary tests: take every whole-day interval of arrivals.
    # One vehicle can have at most floor(span/turn)+1 exits inside the interval
    # from earliest scan until latest deadline. No use of service times here.
    certificates = []
    for left in range(settings["days"]):
        for right in range(left, settings["days"]):
            sub = [q for q in rows if left*DAY <= q["scan"] < (right+1)*DAY]
            if not sub:
                continue
            width = sub[-1]["scan"] + settings["deadline"] - sub[0]["scan"]
            possible = sum(area(v)*v["quantity"]*(1+width//v["turn_s"]) for v in fleet)
            demand = sum(footprint(q) for q in sub)
            if demand > possible:
                certificates.append(dict(first=left+1, last=right+1, n=len(sub),
                                         demand=demand, supply=possible, short=demand-possible))
    best = min(certificates, key=lambda e:(e["last"]-e["first"],-e["short"]), default=None)
    min_trips = -(-total//area(fleet[-1]))
    return dict(demand=total, capacity=capacity, upper_trips=limits, lower_trips=min_trips,
                min_fee_relaxed=min_trips*min(v["cost_fen"] for v in fleet),
                intervals_failed=len(certificates), shortest=best, first=first, last=last)


def units(q, settings):
    base, extra = divmod(q["grams"],q["pieces"])
    check(base > 0, "mass precision")
    return [dict(id=f"{q['i']}.{j}", mm=q["mm"], grossG=base+int(j < extra), liftMm=settings["lift_mm"])
            for j in range(q["pieces"])]


def attempt(cargo, vehicle, settings):
    u = [item for q in cargo for item in units(q, settings)]
    check(all(item["grossG"] <= settings["lift"] for item in u), "lifting")
    result = strip.pack(u,vehicle)
    if result is None:
        return None, "shelf"
    centered = strip.center_block(u,vehicle,result["placements"])
    if not strip.projected(u,vehicle,centered)["centered"]:
        return None, "projection"
    return centered, "ok"


def verify_layout(cargo, v, positions, settings):
    """Independently check counts, the transit sweep, lift, and doubled first moments."""
    items = [item for q in cargo for item in units(q, settings)]
    check(sum(i["grossG"] for i in items) == sum(q["grams"] for q in cargo), "mass conservation")
    check(all(i["grossG"] <= settings["lift"] for i in items), "lift limit")
    check(sum(prod(u["mm"]) for u in items) == sum(q["outer"] for q in cargo), "envelope conservation")
    strip.check_sweep(items, v, positions)
    mass = sum(q["grams"] for q in cargo)
    l, w, _ = v["mm"]
    dx, dy = [sum((2*p[j+1]+u["mm"][j]-mid)*u["grossG"] for u,p in zip(items,positions,strict=True))
              for j,mid in enumerate((l,w))]
    check(abs(dx)*5 <= 3*l*mass and abs(dy) <= 400*mass, "position of mass")
