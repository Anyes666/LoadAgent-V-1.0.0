"""LY-SVC-1.0 逐车独立复算。仅读内存中的作业记录和票面登记，返回匿名计数。

投影筛查沿用物理复核结论。到场时间是订单的估计到场秒，扫描和离场由
动作起止重建。人秒按 36 元/人时折成同数的分，排队和闲置不入人工。
"""
from collections import Counter, defaultdict
from itertools import product


_PEOPLE = {"REVIEW", "TECH", "INSPECTOR", "PORTER", "EXPERT", "ISOTECH", "HAND", "CARRIER"}
_BILL_CREW = {"UNLOAD": ["PORTER"], "REVIEW": ["REVIEW"], "REPACK": ["EXPERT", "PORTER"],
              "REJOIN": ["PORTER"], "FEEDIN": ["PORTER"]}
_UNIT_CREW = {"FORM_SETUP": ["TECH"], "FORM_FIX": ["TECH"], "GAUGE": ["HAND"]}
_TRIP_CREW = {"ACCEPT": ["CARRIER", "INSPECTOR"], "SECURE": ["INSPECTOR"]}
_MODES = ("netFreightFen", "freightFen")
_SIDES = ("A", "B")
_LEVELS = ("zero", "low", "mid", "high")
_LIMIT = 48 * 3600


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _amount(value, minimum=0):
    _need(type(value) is int and value >= minimum, "整数量、金额或秒数无效")
    return value


def _same(actual, expected):
    # Python 中 True == 1，须分开检查状态、分和秒。
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and actual.keys() == expected.keys()
                and all(_same(actual[k], v) for k, v in expected.items()))
    return type(actual) is type(expected) and actual == expected


def _fields(row, **expected):
    for name, value in expected.items():
        _need(name in row and _same(row[name], value), f"{name} 复算不符")


def _index(records):
    index = {}
    for row in records:
        key = row["id"]
        _need(type(key) is str and key.strip() and key not in index, "作业主体标识缺失或重复")
        index[key] = row
    return index


def _work(arm, orders, units, trips):
    owners = orders.keys() | units.keys() | trips.keys()
    _need(len(owners) == len(orders) + len(units) + len(trips), "票、具、车标识冲突")
    roles = arm["roles"]
    _need(len(arm["people"]) == len(_PEOPLE) and set(arm["people"]) == _PEOPLE <= roles.keys(),
          "人工岗位与研究契约不符")
    seconds, by_role = Counter(), Counter()
    occupied, events = defaultdict(list), defaultdict(dict)
    for owner, name, queued, start, end, assets in arm["ops"]:
        _need(owner in owners and _amount(queued) <= _amount(start) < _amount(end)
              and type(assets) is list and len(set(assets)) == len(assets), "动作归属、区间或人员重复")
        seconds[owner] += 0
        humans = []
        for asset in assets:
            role, _, serial = asset.partition(".")
            _need(role in roles, "未登记的动作岗位")
            if role in _PEOPLE:
                _need(serial.isascii() and serial.isdecimal() and not serial.startswith("0")
                      and 1 <= int(serial) <= roles[role]["capacity"], "人工岗位编号无效")
                occupied[asset].append((start, end))
                seconds[owner] += end - start
                by_role[role] += end - start
                humans.append(role)
        if name in ("PUT", "EXAM", "HANDOFF"):
            person = "EXPERT" if name == "EXAM" else "PORTER"
            expected = ["ISOTECH" if orders[owner]["hard"] else person]
        elif name in _BILL_CREW:
            _need(owner in orders, "票级人工归属错误")
            expected = _BILL_CREW[name]
        elif name in _UNIT_CREW:
            _need(owner in units, "载具人工归属错误")
            expected = _UNIT_CREW[name]
        else:
            expected = _TRIP_CREW.get(name, [])
        _need(sorted(humans) == expected, "作业与人工岗位不符")
        if name in ("SCAN", "UNLOAD", "HANDOFF", "EXIT", "ACCEPT", "SECURE"):
            group = orders if name in ("SCAN", "UNLOAD", "HANDOFF") else trips
            _need(owner in group and name not in events[owner], "关键动作重复或归属错误")
            events[owner][name] = (queued, start, end)
        if name == "ACCEPT":
            _need(end - start == 120, "双方确认工时不符")
        if name == "SECURE":
            _need(end - start == 240, "固定复核工时不符")
    _need(seconds.keys() == owners, "作业主体缺失")
    for periods in occupied.values():
        periods.sort()
        _need(all(a[1] <= b[0] for a, b in zip(periods, periods[1:])), "同一人员重复计时")
    for role, usage in roles.items():
        _fields(usage, personS=by_role[role])
        if role in _PEOPLE:
            _fields(usage, serviceS=by_role[role])
    return seconds, events


def _tickets(orders, units, items, seconds, events):
    _need(orders and orders.keys() == items.keys(), "货权与票据分母不符")
    shipped, held, assigned = set(), set(), set()
    for key, row in orders.items():
        item = items[key]
        _need(item["side"] in _SIDES, "货权分组无效")
        fees = {m: _amount(item["fees"][m]) for m in _MODES}
        ids = row["unitIds"]
        _need(type(ids) is list and ids == [f"{key}.{i+1}" for i in range(len(ids))], "票具归属不符")
        assigned.update(ids)
        _fields(row, side=item["side"], **fees, actualDelivery=None, confirmedPenaltyFen=None,
                released=False, staffS=seconds[key] + sum(seconds[u] for u in ids))
        for field in ("pieces", "weightG", "declaredMm3"):
            _amount(row[field], 1)
        arrival = _amount(row["scan"])
        unload, scan = events[key]["UNLOAD"], events[key]["SCAN"]
        _need(arrival < 86400 and arrival <= unload[0] and unload[2] == scan[0], "到场或卸车时点不符")
        start = scan[1]
        _fields(row, scanStart=start, inAt=unload[0])
        if row["kind"] == "HOLD":
            _need(not ids, "外部移交票带装载单元")
            handoff = events[key]["HANDOFF"]
            _need(handoff[0] >= scan[2], "移交早于扫描完成")
            _fields(row, handed=handoff[2], trip=None, exit=None, leadS=None, leadA=None,
                    timeS=None, timeA=None, receiptProxy=None, tareG=0)
            held.add(key)
            continue
        _need(row["kind"] in ("NEW", "FORM", "AUTO") and ids and "HANDOFF" not in events[key],
              "正常发车与移交状态冲突")
        cargo = [units[u] for u in ids]
        _fields(row, pieces=sum(_amount(u["pieces"], 1) for u in cargo),
                weightG=sum(_amount(u["netG"], 1) for u in cargo),
                declaredMm3=sum(_amount(u["declaredMm3"], 1) for u in cargo),
                tareG=sum(_amount(u["tareG"]) for u in cargo))
        departure = events[row["trip"]]["EXIT"][2]
        _need(departure >= scan[2], "离场早于扫描完成")
        _fields(row, handed=None, exit=departure, leadS=departure-start, leadA=departure-arrival,
                timeS=departure-start <= _LIMIT, timeA=departure-arrival <= _LIMIT)
        shipped.add(key)
    _need(assigned == units.keys(), "载具未归属或遗漏")
    return shipped, held


def _accounts(arm, orders, trips, shipped, seconds, events):
    loaded = set()
    for key, trip in trips.items():
        bills = trip["orders"]
        _need(bills and len(set(bills)) == len(bills) and all(k in shipped and k not in loaded for k in bills),
              "整票车次重复、缺失或混入移交")
        loaded.update(bills)
        rows = [orders[k] for k in bills]
        _need(all(r["trip"] == key and r["stop"] == trip["stop"] for r in rows)
              and trip["units"] == [u for r in rows for u in r["unitIds"]], "车、具、票归属冲突")
        volume = sum(r["declaredMm3"] for r in rows)
        common = seconds[key]
        account = dict(commonS=common, staffS=common + sum(r["staffS"] for r in rows))
        for side in _SIDES:
            part = [r for r in rows if r["side"] == side]
            account[side] = None
            if part:
                sums = {f: sum(r[f] for r in part) for f in (*_MODES, "staffS", "weightG", "declaredMm3")}
                share, residue = divmod(sums["declaredMm3"] * common, volume)
                share += int(side == "B" and residue != 0)
                account[side] = dict(sums, n=len(part), allocatedS=share, costFen=sums["staffS"]+share)
        mixed = all(account[s] is not None for s in _SIDES)
        _need((not mixed or arm["mix"] is True) and mixed == ("ACCEPT" in events[key])
              and "SECURE" in events[key] and common == 240 * (1 + mixed), "混装或整车公共人工错误")
        _need(type(trip["projection"]["centered"]) is bool, "投影筛查状态缺失")
        _fields(trip, account=account, mixed=mixed, declaredMm3=volume, exit=events[key]["EXIT"][2],
                timeS=all(r["timeS"] for r in rows), timeA=all(r["timeA"] for r in rows),
                tardyS=sum(not r["timeS"] for r in rows), actualArrival=None, promisedArrival=None,
                actualVehicleProfit=None, reportedVehicleMargin=None, actualSafety=None, release=False)
    _need(loaded == shipped, "未归车的正常发运票")


def _first_true(stop, predicate):
    """在 [0, stop) 搜索首个真值，全假时返回 stop。"""
    start = 0
    while start < stop:
        mid = (start + stop) // 2
        if predicate(mid):
            stop = mid
        else:
            start = mid + 1
    return start


def _cash(account, mode, requested, charge, goal):
    """通过逐分收付条件的单调性二分求端点，独立于原结算公式。"""
    active = [s for s in _SIDES if account[s] is not None]
    owner = requested if requested in active else active[0]
    op, guest = account[owner], account["B" if owner == "A" else "A"]
    income, cost = op[mode], op["costFen"]
    other = guest[mode] if guest else 0
    balance = other - guest["costFen"] if guest else 0
    joint = income - cost - charge + balance
    upper = _first_true(other+1, lambda p: balance-p <= 0) - 1 if guest else 0

    def operator_ok(c, p):
        gross = income + p - c
        return gross >= goal and gross - cost > 0

    ceiling = None
    if upper >= 0 and operator_ok(0, upper):
        ceiling = _first_true(income+other+1, lambda c: not operator_ok(c, upper)) - 1
    lower = _first_true(upper+1, lambda p: operator_ok(charge, p))
    possible = lower <= upper
    _need(possible == (ceiling is not None and charge <= ceiling), "车费阈值与支付条件矛盾")
    if possible:
        for p in (lower, upper):
            operator_net = income - charge + p - cost
            guest_net = balance - p
            _need(operator_net + guest_net == joint and operator_ok(charge, p)
                  and (guest_net > 0 if guest else p == 0), "端点收付不平或未满足经营条件")
    # 先补足经营方的最低缺口，再用购位方可支付的余额抵减；余额为负也须补足。
    shortage = max(0, charge + goal - income, charge + cost + 1 - income)
    extra = max(0, shortage + 1 - balance) if guest else shortage
    return dict(owner=owner, shared=guest is not None, targetFen=goal, actualDirectPass=None,
                reportedVehiclePass=None, feasible=possible, maxCFen=ceiling,
                pMinFen=lower if possible else None, pMaxFen=upper if possible else None,
                combinedFen=joint, freightProxyFen=income+other-charge, additionalFen=extra,
                guestMm3=guest["declaredMm3"] if guest else 0)


def _rates(rows):
    low, high = None, None
    if rows and all(r["feasible"] for r in rows):
        # 整车购位体积一次向上取整，分别搜索全部车辆满足下界与首辆超上界的费率。
        def pay(r, rate):
            return -(-(r["guestMm3"] * rate) // 10**9)
        cap = (max(r["pMaxFen"] for r in rows)+1) * 10**9
        first = _first_true(cap, lambda rate: all(pay(r, rate) >= r["pMinFen"] for r in rows))
        last = _first_true(cap, lambda rate: any(pay(r, rate) > r["pMaxFen"] for r in rows)) - 1
        if first <= last:
            low, high = first, last
    return dict(n=len(rows), feasible=(low is not None) if rows else None,
                minRateFenM3=low, maxRateFenM3=high)


def _cell(trips, quotes, unshipped, charge, goal):
    flags = defaultdict(list)
    excluded = dict(projectedOut=0, lateVehicle=0, economicOut=0, kept=0)
    for key, trip in trips.items():
        q = quotes[key]
        ok = q["feasible"]
        centered, timely = trip["projection"]["centered"], trip["timeS"]
        eligible = centered and timely
        passed = eligible and ok
        n = len(trip["orders"])
        criteria = dict(finance=ok, financeMixed=ok and trip["mixed"], eligible=eligible,
                        joint=passed, jointMixed=passed and trip["mixed"],
                        arriveJoint=centered and trip["timeA"] and ok, centered=centered, timeS=timely,
                        positive=q["combinedFen"] > 0, grossTarget=q["freightProxyFen"] >= goal)
        for field, meets in criteria.items():
            flags[field].append(n if meets else 0)
        reason = next(k for k, test in (("projectedOut", not centered), ("lateVehicle", not timely),
                                        ("economicOut", not ok), ("kept", True)) if test)
        excluded[reason] += n
    counts = {k+"Bills": sum(ns) for k, ns in flags.items()}
    counts.update({k+"Trips": sum(bool(n) for n in ns) for k, ns in flags.items()})
    mix = [q for q in quotes.values() if q["shared"]]
    net = sum(q["combinedFen"] for q in quotes.values())
    caps = [q["maxCFen"] for q in quotes.values() if q["maxCFen"] is not None]
    return dict(counts, **excluded, chargeFen=charge, mixed=len(mix), vehicleCostFen=len(trips)*charge,
                unshippedCostFen=unshipped, dispatchedContributionFen=net, partialOperatingFen=net-unshipped,
                minimumNewRevenueFen=sum(q["additionalFen"] for q in quotes.values()),
                bestCeilingFen=max(caps, default=None), uniformAllShared=_rates(mix),
                uniformNegotiableOnly=_rates([q for q in mix if q["feasible"]]))


def _finance(details, report, trips, charges, goal, base, revenue):
    rows, totals = details["quotes"], report["finance"]
    for table in (rows, totals):
        _need(table.keys() == set(_MODES) and all(table[m].keys() == set(_SIDES)
              and all(table[m][s].keys() == charges.keys() for s in _SIDES) for m in _MODES), "报价组合遗漏")
    result = dict(cells=0, quotes=0, feasibleQuotes=0)
    for m, s, level in product(_MODES, _SIDES, _LEVELS):
        c = charges[level]
        quotes = {key: _cash(v["account"], m, s, c, goal) for key, v in trips.items()}
        _need(_same(rows[m][s][level], quotes), f"{m} {s} {level} 逐车报价、端点或阈值不符")
        cell = _cell(trips, quotes, base["unshippedS"], c, goal)
        _need(_same(totals[m][s][level], cell), f"{m} {s} {level} 联合分母、资金或费率不符")
        _need(cell["partialOperatingFen"] == revenue[m] - len(trips)*c - base["staffS"],
              "整仓收支不平或移交收入混入")
        result["cells"] += 1
        result["quotes"] += len(quotes)
        result["feasibleQuotes"] += cell["financeTrips"]
        if (m, s, level) == ("netFreightFen", "A", "mid"):
            result.update({k: cell[k] for k in ("jointBills", "jointTrips", "arriveJointBills", "arriveJointTrips")})
    return result


def audit_case(arm, items, details, report, charges, *, goal=300000):
    """校核单个非 RETURN 情景，任何不一致抛 ValueError。联合计数取净运费、A 经营、中位报价。"""
    try:
        _amount(goal)
        values = [_amount(charges[k]) for k in _LEVELS]
        _need(charges.keys() == set(_LEVELS) and values == sorted(values) and values[0] == 0, "报价档位错误")
        orders, trips, units = _index(arm["orders"]), _index(arm["trips"]), arm["units"]
        _need(trips and _index(units.values()) == units, "车次为空或载具索引不符")
        seconds, events = _work(arm, orders, units, trips)
        shipped, held = _tickets(orders, units, items, seconds, events)
        _accounts(arm, orders, trips, shipped, seconds, events)
        sent = [orders[k] for k in shipped]
        fleet = list(trips.values())
        new = [r for r in sent if r["kind"] == "NEW"]
        unshipped = sum(seconds[k] for k in held)
        base = dict(n=len(orders), trips=len(trips), shipped=len(sent), transferred=len(held), newN=len(new),
                    mixed=sum(v["mixed"] for v in fleet), centered=sum(v["projection"]["centered"] for v in fleet),
                    onTimeS=sum(r["timeS"] for r in sent), onTimeA=sum(r["timeA"] for r in sent),
                    allOnTime=sum(v["timeS"] for v in fleet), staffS=sum(seconds.values()), unshippedS=unshipped)
        _fields(arm["summary"], **base)
        _fields(report["base"], **base)
        _fields(report["alerts"], masked=base["onTimeS"]-base["onTimeA"],
                newOnTimeS=sum(r["timeS"] for r in new), newOnTimeA=sum(r["timeA"] for r in new),
                beforeScanOver48=sum(r["scanStart"]-r["scan"] > _LIMIT for r in orders.values()),
                pendingBeyondS=sum(orders[k]["handed"]-orders[k]["scanStart"] > _LIMIT for k in held))

        def registered(keys):
            return {m: sum(items[k]["fees"][m] for k in keys) for m in _MODES}

        revenue = registered(shipped)
        _fields(report, recognized=revenue, held=registered(held), totalRegistration=registered(items),
                additionalStaffFen=base["staffS"]-unshipped, unrecognizedExternalCostFen=None,
                penaltyFen=None, netResultKnown=False,
                gates=dict(realDispatch=False, observedPunctuality=None, actualProfit=None, delivered=None))
        result = _finance(details, report, trips, charges, goal, base, revenue)
        return dict(base, **result, units=len(units), ops=len(arm["ops"]), allOnTimeA=sum(v["timeA"] for v in fleet))
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError):
        raise ValueError("复算字段缺失或类型错误") from None
