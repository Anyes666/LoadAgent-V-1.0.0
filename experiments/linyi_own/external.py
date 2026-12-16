"""Recount C4-E bookings, supply rights and settlement on fixed appointments."""

from collections import Counter, defaultdict
from itertools import groupby
from operator import itemgetter


DAY = 86400
WINDOW = 14400
DEPARTURE_DELAY = 7200
DOCK_CHECK = 415
GATE = 45
LOAD_PERIOD = DEPARTURE_DELAY - DOCK_CHECK - GATE
STOCK_LIMIT = (1146210913376, 425734456, 798)
WAIT_FEN = 12000
CHECK_PERSON_SECONDS = 90
PRIOR_TARGET_FEN = 300000


def _price(grams, cube, rate):
    numerator = max(16000 * grams, 5 * cube) * rate[0]
    denominator = 16_000_000_000 * rate[1]
    return (numerator + denominator // 2) // denominator


def _demand(row):
    cube, grams, count = row["book"]
    return [grams, cube, count, row["work"], 0]


def _pool_rights(pools):
    fixed = {}
    by_class = Counter()
    classes = {}
    keys = set()
    for i, pool in enumerate(pools):
        key = pool["key"]
        _, kind, tier = key.split("/")
        if tier == "R":
            continue
        quota = pool["quota"]
        cap = pool["cap"]
        if (tier not in ("N", "L") or key in keys or type(quota) is not int or quota < 0
                or len(cap) != 5 or any(type(x) is not int or x < 0 for x in cap)):
            raise ValueError(f"Invalid external pool: {i}")
        keys.add(key)
        fixed[i] = quota + 1
        classes[i] = (kind, tier)
        by_class[kind, tier] += fixed[i]
    return fixed, classes, by_class


def _check_rows(rows, pools, fixed):
    seen = set()
    for row in rows:
        i, handover, cutoff, exit_time, limit, pool, work, net = (
            itemgetter("i", "handover", "cutoff", "exit", "limit", "pool", "work", "net")(row)
        )
        if any(type(x) is not int for x in (i, handover, cutoff, exit_time, limit, pool, work, net)):
            raise ValueError(f"Expected integer units for external ticket {i}")
        if i in seen:
            raise ValueError(f"Duplicate external ticket: {i}")
        seen.add(i)
        if (handover < max(0, limit - 2 * DAY) or cutoff != (handover // WINDOW + 1) * WINDOW
                or exit_time != cutoff + DEPARTURE_DELAY):
            raise ValueError(f"Invalid C4-E appointment for ticket {i}")
        if pool not in fixed:
            raise ValueError(f"Invalid C4-E pool for ticket {i}: {pool}")
        cube, grams, count = row["book"]
        if (any(type(x) is not int for x in (cube, grams, count)) or min(cube, grams, work) <= 0
                or count != 1):
            raise ValueError(f"Invalid booked units for external ticket {i}")
        if work > LOAD_PERIOD or any(x > cap for x, cap in zip(_demand(row), pools[pool]["cap"], strict=True)):
            raise ValueError(f"External ticket {i} exceeds one C4-E vehicle")


def _close_bus(buses, pool, pool_number, cutoff, ids, load, purchase, net):
    labor = CHECK_PERSON_SECONDS + 2 * load[3]
    extra = WAIT_FEN + labor
    inc = purchase - extra
    full_fee = pool["fee"]
    buses.append(dict(
        bus=len(buses), pool=pool_number, poolKey=pool["key"], ids=ids, cut=cutoff,
        departure=cutoff + DEPARTURE_DELAY, load=load, cap=list(pool["cap"]),
        net=net, gross=None, qty=None, purchase=purchase, extra=extra, labor=labor,
        vehicleWait=WAIT_FEN, inc=inc, topup=max(0, -inc), fullFee=full_fee,
        minBase=max(0, PRIOR_TARGET_FEN - inc), minOther=max(0, PRIOR_TARGET_FEN + full_fee - inc),
        requiredPrior=max(0, PRIOR_TARGET_FEN - max(0, inc)), after=None, diffAfter=None,
        goalBoth=None, preloadRef=None, confirmedMargin=None, safety=None, loadCertified=None,
    ))


def _manifest(rows, pools, rate):
    buses = []
    tickets = {}
    ordered = sorted(rows, key=itemgetter("cutoff", "pool", "handover", "i"))
    for (cutoff, pool_number), queue in groupby(ordered, key=itemgetter("cutoff", "pool")):
        pool = pools[pool_number]
        cap = list(pool["cap"])
        cap[3] = min(cap[3], LOAD_PERIOD)
        ids, load, purchase, net = [], [0] * 5, 0, 0
        for row in queue:
            demand = _demand(row)
            added = [a + b for a, b in zip(load, demand, strict=True)]
            if any(x > y for x, y in zip(added, cap, strict=True)):
                _close_bus(buses, pool, pool_number, cutoff, ids, load, purchase, net)
                ids, load, purchase, net = [], [0] * 5, 0, 0
                added = demand
            i = row["i"]
            price = _price(demand[0], demand[1], rate)
            start = cutoff + DOCK_CHECK + load[3]
            tickets[i] = dict(i=i, bus=len(buses), price=price,
                              loadStart=start, loadEnd=start + row["work"])
            ids.append(i)
            load = added
            purchase += price
            net += row["net"]
        _close_bus(buses, pool, pool_number, cutoff, ids, load, purchase, net)
    return buses, [tickets[row["i"]] for row in rows]


def _rights(buses, limits, pool_groups, label):
    requests = Counter()
    accepted = Counter()
    denied = Counter()
    affected_tickets = 0
    affected_net = 0
    for bus in buses:
        cut = bus["cut"]
        day = cut // DAY
        group = pool_groups[bus["pool"]]
        cap = limits[group]
        requests[cut, group] += 1
        reason = None
        if requests[cut, group] > cap:
            reason = "window"
        elif accepted[day, group] >= 2 * cap:
            reason = "day"
        else:
            accepted[day, group] += 1
        bus[label + "Conditional"] = reason is not None
        bus[label + "ShortReason"] = reason
        if reason is not None:
            denied[reason] += 1
            affected_tickets += len(bus["ids"])
            affected_net += bus["net"]
    return dict(short=denied.total(), tickets=affected_tickets, net=affected_net,
                windowShort=denied["window"], dayShort=denied["day"],
                groups=len(limits), windowLimit=sum(limits.values()), dayLimit=2 * sum(limits.values()))


def _stock(rows):
    movements = defaultdict(lambda: [0, 0, 0])
    for row in rows:
        arrives = movements[row["handover"]]
        leaves = movements[row["exit"]]
        for axis, amount in enumerate(row["book"]):
            arrives[axis] += amount
            leaves[axis] -= amount

    current, peak, peak_at = [0, 0, 0], [0, 0, 0], [None, None, None]
    first_over = None
    over_seconds, previous = 0, 0
    for second, delta in sorted(movements.items()):
        if any(x > cap for x, cap in zip(current, STOCK_LIMIT, strict=True)):
            if first_over is None:
                first_over = previous
            over_seconds += second - previous
        for axis, change in enumerate(delta):
            current[axis] += change
            if current[axis] > peak[axis]:
                peak[axis] = current[axis]
                peak_at[axis] = second
        previous = second
    return dict(peak=peak, peakAt=peak_at, limit=list(STOCK_LIMIT), firstOver=first_over,
                overSeconds=over_seconds, stockPass=over_seconds == 0)


def settle(rows, pools, rate):
    """Return summary, C4-E buses and ticket settlements in the input order.

    Deadlines, stock limits and conditional supply are reported on the original
    appointments. All valid input tickets enter a FIFO manifest and its ledger.
    """
    numerator, denominator = rate
    if type(numerator) is not int or type(denominator) is not int or numerator < 0 or denominator <= 0:
        raise ValueError("Invalid C4-E rate")
    fixed, classes, by_class = _pool_rights(pools)
    _check_rows(rows, pools, fixed)
    buses, tickets = _manifest(rows, pools, rate)
    fixed_supply = _rights(buses, fixed, {pool: pool for pool in fixed}, "fixed")
    class_supply = _rights(buses, by_class, classes, "class")
    conditional = []
    for bus in buses:
        bus["conditionalPurchase"] = bus["fixedConditional"] or bus["classConditional"]
        if bus["conditionalPurchase"]:
            conditional.append(bus)

    windows = Counter(bus["cut"] for bus in buses)
    days = Counter(bus["cut"] // DAY for bus in buses)
    late = [row for row in rows if row["exit"] > row["limit"]]
    totals = {key: sum(bus[key] for bus in buses) for key in ("purchase", "topup", "extra", "requiredPrior", "net")}
    summary = dict(
        tickets=len(tickets), used=len(buses), **totals, needsPrior=sum(bus["requiredPrior"] > 0 for bus in buses),
        late=len(late), lateIds=[row["i"] for row in late],
        maxLateSeconds=max((row["exit"] - row["limit"] for row in late), default=0),
        **_stock(rows), fixedShort=fixed_supply["short"], fixedTickets=fixed_supply["tickets"],
        classShort=class_supply["short"], classTickets=class_supply["tickets"],
        fixedSupply=fixed_supply, classSupply=class_supply, verifiedSupply=None,
        conditionalShort=len(conditional), conditionalTickets=sum(len(bus["ids"]) for bus in conditional),
        activeDays=len(days), maxDay=max(days.values(), default=0), maxWindow=max(windows.values(), default=0),
    )
    return summary, buses, tickets
