"""Independent verifier for the DEV fixed-orientation net-freight certificates.

No planner, ticket selection or placement. All amounts are integer fen.
Only aggregate diagnostics may leave verify().
"""
from collections import Counter, defaultdict
from fractions import Fraction
from math import ceil, floor, prod


TARGET = 300_000
SPAN = 48 * 3600 - (1800 + 415 + 45)
STOP = "L04-P01"
LONG = 17_500


def _require(ok, description):
    if not ok:
        raise ValueError("witness mismatch: " + description)


def _axis(size, room, slots):
    # The largest integer strictly below (slots+1)*size/room. On any
    # disjoint line, summing gives an integer < slots+1. Zero denotes
    # untransformed millimetres. Apply on both axes of a rectangle packing.
    return ceil(Fraction(size * (slots + 1), room)) - 1 if slots else size


def _measure(profile, truck, axes):
    x, y = truck["mm"][0] - 250, truck["door_mm"][0] - 50
    u, v = axes
    cells = sum(_axis(a + 50, x, u) * _axis(b + 50, y, v)
                for a, b, _ in (item["mm"] for item in profile["units"]))
    return cells, (u or x) * (v or y)


def _fits(profile, truck):
    length, _, height = truck["mm"]
    width, door = truck["door_mm"]
    x, y = length - 250, width - 50
    units = profile["units"]
    return (sum(z["grossG"] for z in units) <= truck["payload_g"]
            and sum(prod(z["mm"]) for z in units) <= truck["limit_mm3"]
            and sum(sum(z["times"].values()) for z in units) <= SPAN
            and _measure(profile, truck, (0, 0))[0] <= x * y
            and all(z["mm"][0] + 50 <= x and z["mm"][1] + 50 <= y
                    and z["mm"][2] + z["liftMm"] <= min(height, door) for z in units))


def _repeat(points, room):
    # Relax every template except the density leader. Check every integer
    # multiplicity, including zero, against this continuous envelope.
    ranked = sorted(points, key=lambda p: Fraction(*p), reverse=True)
    value, size = ranked[0]
    slope = Fraction(*ranked[1]) if len(ranked) > 1 else Fraction(0)
    return max(floor(k * value + slope * (room - k * size))
               for k in range(room // size + 1))


def _strict(lanes, trucks, caps, focus):
    proofs = [r for r in caps["rows"] if (r["mode"], r["pool"], r["level"]) == ("P", "S", "lane")]
    expected = {(line, length) for line in lanes for length in trucks}
    _require(len(proofs) == len(expected) == 60 and
             {(r["location"], r["length"]) for r in proofs} == expected, "lane coverage")
    ceilings = {}
    for r in proofs:
        line, length = r["location"], r["length"]
        truck = trucks[length]
        fee = truck["cost_fen"]
        valid = [p for p in lanes[line] if _fits(p, truck)]
        _require(valid and (len(lanes[line]), len(valid), fee) ==
                 (r["templates"], r["fit"], r["fee"]), "admission")
        name, pair = r["bind"]["a"].split(":")
        axes = tuple(map(int, pair.split(",")))
        _require(name == "xy" and len(axes) == 2 and min(axes) >= 0, "projection")
        points = []
        for p in valid:
            used, room = _measure(p, truck, axes)
            _require(used > 0, "unpriced template")
            points.append((p["netFreightFen"], used))
        bound = floor(room * max(Fraction(*point) for point in points))
        _require((bound, bound - fee) == (r["net"], r["A"]), "dual bound")
        ceilings[line, length] = bound - fee
        if (line, length) == ("L11", LONG):
            _require(axes == (27, 4), "repeat grid")
            tight = _repeat(points, room)
    fee = trucks[LONG]["cost_fen"]
    fractional = ceilings.pop(("L11", LONG)) + fee
    other = max(ceilings.values())
    gap = fee + TARGET - tight
    _require(other <= tight - fee < TARGET and tight <= fractional
             and (tight, tight - fee) == (1_071_000, 247_952), "global ceiling")
    _require((focus["fractional"], focus["upper"], focus["fee"], focus["gap"], focus["bestOther"])
             == (fractional, tight, fee, gap, other), "integer focus")
    return dict(classes=len(expected), fractionalNet=fractional, netCap=tight, fee=fee,
                marginCap=tight-fee, gap=gap, otherMarginCap=other, location="L11", length=LONG)


def _whole(items, mass, room, *, all_slopes=False):
    """Convolve counts of identical high-value triples, never ticket identities.

    Each other ticket satisfies n <= p*g + q*c + max(0,n-p*g-q*c).
    Sum positive excess over the entire window, including all omitted tickets.
    """
    _require(all(n > 0 and g > 0 and c >= 0 for n, g, c in items), "domain")
    high = Counter(t for t in items if t[0] >= 100_000)
    low = [t for t in items if t[0] < 100_000]
    prices = [(0, 0), (0, 4500)]
    if low:
        prices.append((max(Fraction(n, g) for n, g, _ in low), 0))
        if all(c for _, _, c in low):
            prices.append((0, max(Fraction(n, c) for n, _, c in low)))
        if all_slopes:
            prices.extend((0, q) for q in {Fraction(n, c) for n, _, c in low if c})
            prices.extend((p, 0) for p in {Fraction(n, g) for n, g, _ in low})
    supports = [(p, q, sum(max(0, n - p*g - q*c) for n, g, c in low)) for p, q in prices]
    totals = [(0, mass, room)]
    for (n, g, c), count in high.items():
        totals = [(s + i*n, a - i*g, b - i*c) for s, a, b in totals
                  for i in range(count + 1) if a >= i*g and b >= i*c]
    upper = max(s + floor(min(p*a + q*b + z for p, q, z in supports)) for s, a, b in totals)
    cases = prod(k + 1 for k in high.values())
    return upper, cases, cases - len(totals)


def _timed(traffic, t, truck, axis, need):
    """For a FLEX start t the earliest scan fixes a deadline at t + 48h.

    If even the k highest revenues are insufficient, at least k+1 tickets
    must load. Their service cannot take less than the k+1 shortest times.
    No assumption that the same tickets maximise revenue and minimise time.
    """
    pool = [(s, p["netFreightFen"], sum(sum(u["times"].values()) for u in p["units"]), p)
            for s, p in traffic if t <= s <= t + SPAN]
    smaller_loads = 0
    while pool and min(s for s, *_ in pool) == t:
        total = 0
        for count, value in enumerate(sorted((e[1] for e in pool), reverse=True), start=1):
            total += value
            if total >= need:
                # Retain an unconditional upper bound even for loads that
                # never needed enough tickets to trigger this time cut.
                smaller_loads = max(smaller_loads, total - value)
                break
        else:
            return max(smaller_loads, total)
        seconds = sum(sorted(e[2] for e in pool)[:count])
        subset = [e for e in pool if e[0] + seconds <= t + SPAN]
        if len(subset) == len(pool):
            items = [(n, sum(u["grossG"] for u in p["units"]), _measure(p, truck, (axis, 4))[0])
                     for _, n, _, p in pool]
            return max(smaller_loads, _whole(items, truck["payload_g"], axis*4, all_slopes=True)[0])
        pool = subset
    return smaller_loads


def _summary(values, threshold):
    peak = max(values)
    return dict(windows=len(values), netCap=peak, gap=threshold-peak,
                remaining=sum(x >= threshold for x in values))


def _windows(d, trucks, traffic, screen, rem, integer, cuts):
    prior = [w for w in d["detail/windows"] if w[1] == "P"]
    flex = {(w[2], w[4]) for w in prior}
    _require(len(flex) == len(prior) == 171 and
             Counter(k for k, _ in flex) == {13000: 16, LONG: 155}
             and all(w[0] == "STANDARD" and w[3] == STOP for w in prior), "prior scope")
    scans = {s for s, _ in traffic}
    _require(len(traffic) == 773 and all(t in scans for _, t in flex), "scan coverage")
    stock = {}
    for r in rem["rows"]:
        key = r["clock"], r["startS"]
        where = r["level"], r["location"]
        _require((r["pool"], r["length"]) == ("B", LONG)
                 and where in (("lane", "L04"), ("stop", STOP))
                 and (key, where) not in stock, "residual identity")
        stock[key, where] = r["stock"]
    keys = {(r["clock"], r["time"]) for r in cuts}
    _require(len(keys) == len(cuts) == integer["proofWindows"] == 48
             and len(stock) == integer["priorCount"] == 96 and
             Counter(k for k, _ in keys) == {"FLEX": 46, "RESERVE": 2}, "residual coverage")
    _require(all((LONG, t) in flex if k == "FLEX" else
                 t in range(100800, 31*86400, 86400) for k, t in keys), "clock domain")
    rows = Counter({(r["clock"], r["level"], r["location"], r["pool"], r["length"]): r["remaining"]
                    for r in screen["rows"] if r["remaining"]})
    _require(rows == Counter((clock, level, place, "B", LONG)
                             for (clock, _), (level, place) in stock), "screen coverage")

    # Use the complete inclusive scan window, without time or eligibility refinements.
    results = {}
    legacy = {}
    tightened = {}
    for length, axis in [(13000, 20), (LONG, 27)]:
        truck = trucks[length]
        stream = [(scan, (p["netFreightFen"], sum(u["grossG"] for u in p["units"]),
                          _measure(p, truck, (axis, 4))[0])) for scan, p in traffic]
        spans = [("FLEX", t) for k, t in flex if k == length]
        if length == LONG:
            spans.extend(key for key in keys if key[0] == "RESERVE")
        previous = []
        refined = []
        target = truck["cost_fen"] + TARGET
        for clock, t in spans:
            begin = t if clock == "FLEX" else t - SPAN
            entries = [triple for s, triple in stream if begin <= s <= begin + SPAN]
            cap, count, rejected = _whole(entries, truck["payload_g"], axis*4)
            if clock == "FLEX":
                previous.append(cap)
                refined.append(cap if cap < target else min(cap, _timed(traffic, t, truck, axis, target)))
            if length == LONG and (clock, t) in keys:
                results[clock, t] = (cap, count, rejected, len(entries), sum(e[0] for e in entries))
        legacy[str(length)] = _summary(previous, target)
        tightened[str(length)] = _summary(refined, target)

    need = trucks[LONG]["cost_fen"] + TARGET
    for r in cuts:
        key = r["clock"], r["time"]
        cap, count, rejected, tickets, supply = results[key]
        _require((cap, count, rejected, tickets, need, need-cap, False) ==
                 (r["netCap"], r["cases"], r["tooBig"], r["tickets"], r["threshold"],
                  r["gap"], r["notExcluded"]) and cap < need, "whole-ticket proof")
        _require(stock[key, ("lane", "L04")] == stock[key, ("stop", STOP)] == supply, "window supply")
    _require(integer["wholeRemaining"] == 0 and integer["tested"] == sum(x[1] for x in results.values())
             and max(x[0] for x in results.values()) == 1_119_000, "peak")
    clocks = {key: _summary([v[0] for (clock, _), v in results.items() if clock == key], need)
              for key in ("FLEX", "RESERVE")}
    def aggregate(groups):
        return dict(windows=len(prior), remaining=sum(x["remaining"] for x in groups.values()),
                    byLength=groups)
    return clocks, aggregate(legacy), aggregate(tightened)


def verify(d, caps, screen, rem, integer, cuts):
    """Check fixed DEV evidence, failing closed for mismatched certificates."""
    trucks = {v["mm"][0]: v for v in d["CONT_vehicles"]["templates"] if v["source"] == "CONTRACT"}
    _require(sorted(trucks) == [4200, 6800, 9600, 13000, LONG], "truck lengths")
    lanes = defaultdict(list)
    local = {}
    for p, label in zip(d["profiles"], d["labels"], strict=True):
        if p["channel"] != "STANDARD":
            _require(label["cohort"] != "STRICT", "strict channel")
            continue
        recipe = p["recipe"]
        _require(recipe["orientation"] == "XYZ" and not recipe["crossOrderStack"]
                 and not recipe["crossUnitStack"] and p["units"], "orientation")
        if label["cohort"] == "STRICT":
            lanes[p["lane"]].append(p)
        if p["stop"] == STOP:
            local[p["id"]] = p
    _require(set(lanes) == {f"L{i:02d}" for i in range(1, 13)}, "lane identity")
    strict = _strict(lanes, trucks, caps, integer["focus"])
    traffic = [(e["scan"], local[e["base"]]) for e in d["history/EXT"] if e["base"] in local]
    clocks, legacy, tight = _windows(d, trucks, traffic, screen, rem, integer, cuts)
    return dict(money="fen", strict=strict, clocks=clocks, legacy=legacy, legacyTight=tight)
