"""LY-MODE-1.0 可携带复算器。Python 3.10+，仅标准库，仅读取交付文件。

python -B verify_modes.py [交付根目录]
核验模型输入到票、班、账的对应关系。仓内时刻、装具、外部行车代理和价格
来源取自冻结资料，不推断实车安全、实际供给、签收或利润。
"""
import json
import sys
from collections import Counter, defaultdict, deque
from hashlib import sha256
from pathlib import Path


WINDOWS = {1: 1399, 7: 8680, 14: 17700, 30: 41334}
MODES = {"M1": "none", "R": "observed", "D": "day", "A": "paired",
         "M2": "reserve", "M3": "reserve", "C4E": None, "C4I": None}
RATES = {"single.q25": [1912480000, 92609], "single.q50": [753730100000, 32905377],
         "single.q75": [9614304500000, 376142253], "legacy.q50": [1397551000000, 57176487],
         "all.q50": [37000000, 1303], "single.carrier.q50": [321925000000, 9963729]}
RATE = RATES["single.q50"]
# 固定开发流的共用身份列。仓内方案不同的列不参与此指纹。
IDENTITY = "order base day arrival lane point channel risk kind qty grams cube netInput grossInput".split()
FINGERPRINT = {
    1: "f9bea35ef33546fac9d7854b32d28782af2d97f5b2f3ef0d4c47aee144a75507",
    7: "ca00e8e1e5e9c77fd57ac2899e3130fb0fe063d42c48e56fbc0be018b98ad47b",
    14: "9d5d8c911b82b5437ad384aa74d5722efe4fa06c8c75ce8f9df05f60fccac42e",
    30: "42d443a01003f8bdd1682b3cc429b171e5106dcf4235c82d62a0788341e363c0",
}
FLOW = "qty grams cube netInput grossInput".split()
TOTAL = FLOW + "net gross paidS transfer packing readyWait preWait postWait price".split()
PAY = "extra labor vehicleWait inc topup fullFee minBase minOther".split()
GOAL = 300000
DELAY = 7200
DEADLINE = 172800


def check(ok, error):
    if not ok:
        raise ValueError(error)


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "duplicate JSON key")
    return result


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def match(row, **expected):
    for k, v in expected.items():
        if k not in row or type(row[k]) is not type(v) or row[k] != v:
            raise ValueError(f"mismatch in {k}")
        if isinstance(v, (dict, list)):
            # JSON 中布尔量、浮点数不能替代整数索引或金额。
            check(same_types(row[k], v), f"noncanonical value in {k}")


def same_types(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return all(same_types(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict):
        return all(same_types(a[k], b[k]) for k in b)
    return True


def identify(tickets, days):
    check(len(tickets) == WINDOWS[days], "ticket count")
    seen = set()
    columns = []
    for i, t in enumerate(tickets):
        match(t, i=i, day=t["arrival"] // 86400)
        check(t["order"] not in seen, f"duplicate order at {i}")
        seen.add(t["order"])
        columns.append([t[k] for k in IDENTITY])
    stream = json.dumps(columns, separators=(",", ":")).encode()
    check(sha256(stream).hexdigest() == FINGERPRINT[days], "cohort identity or order")


def price(grams, cube, rate=RATE):
    # 计费吨按重量和 5/16 倍体积取大。分子分母均为整数，半分向上。
    numerator = max(16000 * grams, 5 * cube) * rate[0]
    denominator = 16_000_000_000 * rate[1]
    return (numerator + denominator // 2) // denominator


def demand(q, reference):
    return [q[7], q[8], 1, q[10], q[9]] if reference else [q[3], q[4], 1, q[5], 0]


def roster(model, arm):
    end = max(model["horizon"], max(q[0] for q in model["layers"][arm]))
    paid = ((end + 28799) // 28800) * 28800
    return paid * (28 if arm == "ID" else 24), paid * 29


def offers_for(model, mode, buses):
    if MODES[mode] is not None:
        return model["calendars"][MODES[mode]]
    # C4 是按实际用量出具的凭证，每班都必须有货，截点和顺序逐票重验。
    offers = [[b["cut"], b["pool"]] for b in buses]
    check(offers == sorted(offers), "C4 offer order")
    return offers


def manifest(rows, offers, pools, mode):
    """按模型中每个池的 FIFO 队首检验。返回每票状态和每班载荷。"""
    reference = mode == "R"
    strict = MODES[mode] is None
    queues = defaultdict(deque)
    states = [6] * len(rows)
    for i in sorted(range(len(rows)), key=lambda j: (rows[j][0], j)):
        q = rows[i]
        g = q[6 if reference else 2]
        if q[0] > q[1]:
            states[i] = 7
        elif mode == "M1":
            states[i] = 2
        elif g < 0:
            states[i] = {-2: 3, -1: 4}[g]
        elif any(x > y for x, y in zip(demand(q, reference), pools[g]["cap"], strict=True)):
            states[i] = 5
        else:
            queues[g].append(i)
    manifests = {}
    for b, (cut, g) in enumerate(offers):
        check(type(g) is int and type(cut) is int and 0 <= g < len(pools) and cut >= 0, "invalid offer")
        queue = queues[g]
        cap = pools[g]["cap"]
        ids, load = [], [0] * 5
        while queue:
            i = queue[0]
            q = rows[i]
            if q[0] + int(strict) > cut:
                break
            if q[1] < cut + DELAY:
                queue.popleft()
                continue
            next_load = [a + n for a, n in zip(load, demand(q, reference), strict=True)]
            if any(a > c for a, c in zip(next_load, cap, strict=True)):
                break
            if strict:
                check(cut == (q[0] // 14400 + 1) * 14400, "C4 appointment")
            ids.append(queue.popleft())
            states[i] = 1
            load = next_load
        if ids:
            manifests[b] = (ids, load)
        elif strict:
            raise ValueError("empty C4 bus")
    check(not strict or all(s == 1 for s in states), "incomplete C4 schedule")
    return states, manifests


def waiting(seconds):
    return (max(seconds, 0) + 17) // 18


def ticket(t, q, state, mode, pools):
    release, limit, g, grams, cube, work, ref, *_ = q
    check(all(type(v) is int for v in q) and min(grams, cube, work) > 0, "model units")
    check(all(type(t[k]) is int for k in TOTAL + ["unload", "scan", "ready"]), "ticket units")
    call = release - work
    check(t["arrival"] <= t["unload"] <= t["scan"] <= t["ready"] <= call, "warehouse clock")
    check(0 <= g < len(pools), "pool index")
    point, service, tier = pools[g]["key"].split("/")
    check(point == t["point"] and tier in ("N", "L")
          and service == (t["risk"] if t["channel"] == "ISO" else t["channel"]), "pool identity")
    own = mode == "M1"
    number = ref if mode == "R" else g
    if mode == "R" and ref >= 0:
        check(pools[ref]["key"] == point + "/STANDARD/R" and t["channel"] == "STANDARD", "R pool")
    fallback = (grams, cube) != (t["grams"], t["cube"])
    route = {"STANDARD": "NORMAL", "EXPERT": "SPECIAL", "ISO": "RISK"}[t["channel"]]
    match(t, route="FALLBACK" if fallback else route)
    packing = 7000 if fallback else 0
    if mode == "R" and ref >= 0 and state in (1, 6):
        packing = {"LOOSE": 300, "BUNDLE": 500}[t["kind"]]
    match(t, limit=limit, scan=limit-DEADLINE, status=state,
          pool=None if own or number < 0 else number, handover=None if own else release,
          call=None if own else call, packing=packing, transfer=0 if own else 2000,
          readyWait=0 if own else waiting(call-t["ready"]), preWait=waiting(t["unload"]-t["arrival"]),
          postWait=0 if own else waiting((t["exit"] if state == 1 else limit+1)-release),
          receipt=None, finalSafety=None, penalty=None)
    if state != 1:
        match(t, bus=None, cutoff=None, exit=None, loadStart=None, loadEnd=None, roadProxyS=None,
              etaProxy=None, book=None, work=0, length=0, net=0, gross=0, price=0)
        return
    weight, volume, _, seconds, length = demand(q, mode == "R")
    check(type(t["roadProxyS"]) is int and t["roadProxyS"] > 0, "road proxy")
    match(t, work=seconds, length=length, book=[volume, weight, 1], net=t["netInput"],
          gross=t["grossInput"], price=price(weight, volume), etaProxy=t["exit"]+t["roadProxyS"])


def bus(v, b, offer, manifest_row, pool, tickets):
    cut, g = offer
    ids, load = manifest_row
    departure = cut + DELAY
    cursor = cut + 415
    purchase = net = gross = qty = 0
    for i in ids:
        t = tickets[i]
        match(t, bus=b, cutoff=cut, pool=g, loadStart=cursor, loadEnd=cursor+t["work"], exit=departure)
        check(t["handover"] <= cut and t["scan"] <= departure <= t["limit"], "service clock")
        cursor += t["work"]
        purchase += t["price"]
        net += t["net"]
        gross += t["gross"]
        qty += t["qty"]
    check(cursor <= departure - 45, "gate time")
    labor = 90 + 2 * load[3]
    inc = purchase - 12000 - labor
    after = pool["margin"] + inc if pool["anchor"] else None
    diff = pool["diff"] + inc if pool["anchor"] else None
    match(v, bus=b, pool=g, poolKey=pool["key"], ids=ids, cut=cut, departure=departure,
          load=load, cap=pool["cap"], net=net, gross=gross, qty=qty, purchase=purchase,
          labor=labor, vehicleWait=12000, extra=labor+12000, inc=inc, topup=max(0, -inc),
          fullFee=pool["fee"], minBase=max(0, GOAL-inc), minOther=max(0, pool["fee"]+GOAL-inc),
          after=after, diffAfter=diff, goalBoth=min(after, diff) >= GOAL if pool["anchor"] else None,
          preloadRef=pool["anchor"], confirmedMargin=None, safety=None, loadCertified=None)


def sums(rows, keys):
    return {k: sum(r[k] for r in rows) for k in keys}


def accounts(case, mode, orders, buses, offers, pools, wages):
    t, p = sums(orders, TOTAL), sums(buses, PAY)
    counts = Counter(str(o["status"]) for o in orders)
    sent = counts["1"]
    flow = {}
    for name, shipped in (("shipped", True), ("remaining", False)):
        group = [o for o in orders if (o["status"] == 1) == shipped]
        flow[name] = dict(n=len(group), **sums(group, FLOW))
    match(case, id=mode, n=len(orders), sent=sent, left=len(orders)-sent, scan48=sent,
          arrival48=sum(o["exit"] - o["arrival"] <= DEADLINE for o in orders if o["status"] == 1),
          proxy48=sum(o["etaProxy"] <= o["limit"] for o in orders if o["status"] == 1),
          proxyMissing=0, byReason=dict(counts), used=len(buses), offered=len(offers),
          empty=len(offers)-len(buses), total=t, pay=p, flow=flow, unverifiedRevenue=t["net"],
          incrementalLoss=sum(v["inc"] < 0 for v in buses), feeWeakSpot=min((v["inc"] for v in buses), default=None),
          actualReceipt=None, approvedGeometry=0, observedCoordinates=None)
    match(case, goalBoth=sum(v["goalBoth"] for v in buses) if mode == "R" else None,
          syntheticFixedBuses=len(buses) if mode == "R" else 0)
    match(case["gates"], fullCoverage=sent == len(orders), onTime=sent == len(orders), ownTrips=0,
          ownGoal=None, otherOperatorGoal=None, confirmedProfit=None, jointBusiness="NO_GO", optimization=False)
    if mode == "M1":
        match(case, account=None)
        return
    salary, full = wages
    counted = salary + t["transfer"] + t["packing"] + t["readyWait"]
    fixed = counted + t["preWait"] + t["postWait"]
    room = t["net"] - fixed
    net = room - t["price"]
    purchased = {v["bus"]: v["purchase"] for v in buses}
    minimum = [price(*pool["cap"][:2]) for pool in pools]
    reserved = sum(max(minimum[g], purchased.get(b, 0)) for b, (_, g) in enumerate(offers))
    new = room - p["extra"] - p["fullFee"]
    check(net + p["inc"] == room - p["extra"], "intercompany cancellation")
    match(case, unusedNewTruckCost=sum(pools[g]["fee"] for b, (_, g) in enumerate(offers) if b not in purchased))
    match(case["account"], salary=salary, fullRoster=full, fixed=fixed, noExtraWait=counted,
          oldScope=t["net"]-counted-t["price"], net=net, gross=net+t["gross"]-t["net"],
          directOnly=net+salary-t["paidS"], fullStaffNet=net+salary-full, reserved=reserved,
          reservedNet=room-reserved, netProtected=net-p["topup"], beforeTransfer=room,
          combined=room-p["extra"], newTruck=new, newTruckTarget=new-GOAL*len(buses),
          noSettlement=-fixed-t["price"], actualProfit=None)
    match(case["gates"], buyerPositive=net > 0, protectedBuyerPositive=net > p["topup"])


def contract(record, offers, pools):
    waves = Counter(c for c, _ in offers)
    days = Counter(c // 86400 for c, _ in offers)
    by_pool = Counter(tuple(o) for o in offers)
    peak = Counter()
    excess = []
    for (_, g), n in by_pool.items():
        peak[g] = max(peak[g], n)
        if n > pools[g]["quota"] + 1:
            excess.append(n - pools[g]["quota"] - 1)
    limit = sum(p["quota"] + 1 for p in pools if not p["anchor"])
    idle = len(days) * 2 * limit - len(offers)
    match(record, used=len(offers), cutoffCount=len(waves), dayCount=len(days), maxCut=max(waves.values()),
          maxDay=max(days.values()), waveLimit=limit, dayLimit=2*limit, peakPerPoolSum=sum(peak.values()),
          uncalledDays=idle, overPool=sum(excess), overPoolWindows=len(excess), distinctPools=len(peak),
          fixedPoolSufficient=not excess, verifiedSupply=None,
          volumeRightsSufficient=max(waves.values()) <= limit and max(days.values()) <= 2*limit)
    return idle


def risk(record, case, orders, buses, idle):
    a = case["account"]
    prices = record["prices"]
    check(set(prices) == set(RATES) | {"special25"}, "rate cases")
    for name, rate in {**RATES, "special25": RATE}.items():
        charge = short = top = 0
        for b in buses:
            subtotal = 0
            for i in b["ids"]:
                t = orders[i]
                cube, grams, _ = t["book"]
                value = price(grams, cube, rate)
                if name == "special25" and t["channel"] != "STANDARD":
                    value = (5 * value + 2) // 4
                subtotal += value
            charge += subtotal
            short += subtotal < b["extra"]
            top += max(0, b["extra"] - subtotal)
        buyer = a["beforeTransfer"] - charge
        match(prices[name], rate=rate, charge=charge, short=short, shortFen=top, buyer=buyer,
              protected=buyer-top, fullStaff=buyer-top+a["salary"]-a["fullRoster"])
    post = a["netProtected"]
    sales = case["total"]["net"]
    gaps = [max(0, GOAL-max(0, v["inc"])) for v in buses]
    floor = sum(max(v["extra"], sum(max(orders[i]["price"], 2 * orders[i]["work"]) for i in v["ids"]))
                for v in buses)
    match(record["terms"], topup=case["pay"]["topup"], netAfterMinimum=post, idleRights=idle,
          planPriceLosses=case["incrementalLoss"], protectedNonnegative=len(buses),
          requiredPreexisting=sum(gaps), needsBase=sum(g > 0 for g in gaps), maxPriorNeed=max(gaps),
          requiredBeforeAnyDeductions=sum(max(0, GOAL+v["fullFee"]-max(0, v["inc"])) for v in buses),
          fullStaff=post+a["salary"]-a["fullRoster"], grossAfterMinimum=a["gross"]-case["pay"]["topup"],
          retentionFloorBps=(sales-post)*10000//sales+1, netAfterOnePct=post-(sales+50)//100,
          netAfterFivePct=post-(5*sales+50)//100, ticketAndBusFloor=a["beforeTransfer"]-floor,
          oneMoreFullPosition=post-(a["fullRoster"]-a["salary"])//(1 if case["id"] in ("C4I", "M3") else 5),
          perTicketHeadroom=(post-1)//case["sent"] if post > 0 else None,
          perCallHeadroom=(post-1)//len(buses) if post > 0 else None,
          perIdleHeadroom=(post-1)//idle if post > 0 and idle else None,
          allExternalConfirmed=False, preexistingVerified=None, actualSettlement=None)


def verify_case(root, days, mode, case, pools, model, supplement, risks):
    label = f"{days}_{mode}"
    arm = "ID" if mode in ("M1", "M3", "C4I") else "EXT"
    rows = model["layers"][arm]
    orders, buses = [read(root / "data" / folder / f"{label}.json") for folder in ("orders", "buses")]
    identify(orders, days)
    offers = offers_for(model, mode, buses)
    states, manifests = manifest(rows, offers, pools, mode)
    check(len(buses) == len(manifests), "bus count")
    for i, (t, q, state) in enumerate(zip(orders, rows, states, strict=True)):
        try:
            ticket(t, q, state, mode, pools)
        except ValueError as exc:
            raise ValueError(f"order {i}: {exc}") from exc
    for v, (b, job) in zip(buses, manifests.items(), strict=True):
        try:
            bus(v, b, offers[b], job, pools[offers[b][1]], orders)
        except ValueError as exc:
            raise ValueError(f"bus {b}: {exc}") from exc
    accounts(case, mode, orders, buses, offers, pools, roster(model, arm))
    if mode != "M1":
        idle = case["empty"]
        if MODES[mode] is None:
            idle = contract(supplement["contract"][label], offers, pools)
        risk(risks["terms"][label], case, orders, buses, idle)


def verify(root: Path) -> dict:
    root = Path(root)
    main, supplement, risks = [read(root / "evidence" / f"{name}.json")
                               for name in ("summary", "supplement", "risk")]
    match(main, version="LY-MODE-1.0", rate=RATE)
    primary = {f"{d}_{k}" for d in WINDOWS for k, v in MODES.items() if v is not None}
    extra = {f"{d}_{k}" for d in WINDOWS for k, v in MODES.items() if v is None}
    check(set(main["cases"]) == primary and set(supplement["cases"]) == set(supplement["contract"]) == extra,
          "case coverage")
    cases = main["cases"] | supplement["cases"]
    check(set(risks["terms"]) == {k for k in cases if not k.endswith("_M1")}, "risk coverage")
    pools = read(root / "data" / "pools.json")
    check(len(pools) == len({p["key"] for p in pools}) == 167, "pool identities")
    for days in WINDOWS:
        model = read(root / "data" / f"model{days}.json")
        match(model, horizon=days*86400, delay=DELAY, dock=415, caps=[p["cap"] for p in pools],
              end=1+max(q[1] for rows in model["layers"].values() for q in rows))
        for mode in MODES:
            label = f"{days}_{mode}"
            try:
                verify_case(root, days, mode, cases[label], pools, model, supplement, risks)
            except (ValueError, KeyError, TypeError, IndexError, ArithmeticError) as exc:
                raise ValueError(f"{label}: {exc}") from exc
    return dict(version=main["version"], status="PASS", cases=len(cases),
                tickets=sum(c["n"] for c in cases.values()), sent=sum(c["sent"] for c in cases.values()),
                buses=sum(c["used"] for c in cases.values()))


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit("usage: python -B verify_modes.py [root]")
    try:
        print(json.dumps(verify(Path(sys.argv[1]) if len(sys.argv) == 2 else Path(__file__).resolve().parent)))
    except (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError) as error:
        sys.exit(f"FAIL: {error}")
