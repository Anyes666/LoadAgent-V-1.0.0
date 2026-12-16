"""手算整车与负面对照。样本为构造数据，不调用原账本或结算模块。"""
from copy import deepcopy
from itertools import product

import pytest

from experiments.linyi_service.recount import _cash, _rates, audit_case


NET, GROSS = "netFreightFen", "freightFen"
PRICES = dict(zero=0, low=120000, mid=730000, high=1350000)
M3 = 10**9


def _fees(net, gross):
    return {NET: net, GROSS: gross}


def _example(mode, operator, level, projected, punctual):
    # 混合车上 A、B 分别承担 78、425 分人工，体积比 1:6。
    # 每行依次为车费上限、零车费时经营目标与本方运费之差、客方支付上限、购位方数。
    limit, gap, upper, volume = {
        (NET, "A"): (730000, -600000, 130000, 6),
        (NET, "B"): (730347, 169574, 899921, 1),
        (GROSS, "A"): (1350000, -700000, 650000, 6),
        (GROSS, "B"): (1350347, -350426, 999921, 1),
    }[mode, operator]
    c = PRICES[level]
    ok = c <= limit
    lo = max(0, c+gap)
    solo_ok = mode == GROSS and level in ("zero", "low")
    revenue = 1030426 if mode == NET else 1650426
    single = 290000 if mode == NET else 420000
    same = dict(targetFen=300000, actualDirectPass=None, reportedVehiclePass=None)
    mixed = dict(same, owner=operator, shared=True, feasible=ok, maxCFen=limit,
                 pMinFen=lo if ok else None, pMaxFen=upper if ok else None,
                 combinedFen=revenue-c-503, freightProxyFen=revenue-c, guestMm3=volume*M3,
                 additionalFen=max(0, c-limit))
    solo = dict(same, owner="B", shared=False, feasible=solo_ok, maxCFen=None if mode == NET else 120000,
                pMinFen=0 if solo_ok else None, pMaxFen=0 if solo_ok else None,
                combinedFen=single-c-250, freightProxyFen=single-c, guestMm3=0,
                additionalFen=max(0, 300000+c-single))
    # 体积均为整立方米，支付区间可能有解而整数费率无解。
    first, last = (lo + volume - 1)//volume, upper//volume
    rate_ok = ok and first <= last
    rate = dict(n=1, feasible=rate_ok, minRateFenM3=first if rate_ok else None,
                maxRateFenM3=last if rate_ok else None)
    empty = dict(n=0, feasible=None, minRateFenM3=None, maxRateFenM3=None)
    joint_solo = projected and punctual and solo_ok
    income = revenue + single - c*2
    cell = dict(chargeFen=c, vehicleCostFen=c*2, mixed=1, unshippedCostFen=20,
                dispatchedContributionFen=income-753, partialOperatingFen=income-773,
                bestCeilingFen=limit, uniformAllShared=rate, uniformNegotiableOnly=rate.copy() if ok else empty,
                minimumNewRevenueFen=mixed["additionalFen"]+solo["additionalFen"],
                projectedOut=int(not projected), lateVehicle=int(projected and not punctual),
                economicOut=2*int(not ok)+int(projected and punctual and not solo_ok), kept=2*ok+joint_solo)
    for key, (a, b) in dict(finance=(ok, solo_ok), financeMixed=(ok, False), eligible=(True, projected and punctual),
                            joint=(ok, joint_solo), jointMixed=(ok, False), arriveJoint=(False, joint_solo),
                            centered=(True, projected), timeS=(True, punctual),
                            positive=(revenue-c > 503, single-c > 250),
                            grossTarget=(revenue-c >= 300000, solo_ok)).items():
        cell[key+"Bills"] = 2*a + b
        cell[key+"Trips"] = a + b
    return dict(pair=mixed, single=solo), cell


def _case(*, projected=True, punctual=True):
    people = "REVIEW TECH INSPECTOR PORTER EXPERT ISOTECH HAND CARRIER".split()
    usage = dict(PORTER=43, INSPECTOR=600, CARRIER=120, HAND=10)
    roles = {r: dict(personS=usage.get(r, 0), serviceS=usage.get(r, 0), capacity=1)
             for r in [*people, "RFID", "DWS"]}
    items = dict(left=dict(side="A", fees=_fees(900000, 1000000)),
                 right=dict(side="B", fees=_fees(130426, 650426)),
                 third=dict(side="B", fees=_fees(290000, 420000)),
                 outside=dict(side="A", fees=_fees(50000000, 70000000)))
    orders, ops, units = [], [], {}
    last = 172000 if punctual else 173460
    for key, scan, start, departure, trip, volume, n, cost in (
        ("left", 10, 20, 172820, "pair", 1, 1, 10),  # 刚好 48 h。到场口径已超时。
        ("right", 30, 33, 172820, "pair", 6, 2, 13),
        ("third", 50, 60, last, "single", 1, 1, 10),
        ("outside", 70, 80, None, None, 1, 0, 20),
    ):
        item = items[key]
        ids = [f"{key}.{i+1}" for i in range(n)]
        ops.extend([[key, "UNLOAD", scan, scan, start, ["PORTER.1"]],
                    [key, "SCAN", start, start, start+1, ["RFID.1"]]])
        for i, uid in enumerate(ids):
            units[uid] = dict(id=uid, netG=1000, tareG=30, declaredMm3=volume*M3//n, pieces=1)
            t = start + 5*i + 2
            op, asset = ("GAUGE", "HAND.1") if n == 2 else ("DWS", "DWS.1")
            ops.append([uid, op, t, t, t+5, [asset]])
        orders.append(dict(id=key, stop="destination", side=item["side"], unitIds=ids, hard=False,
                           kind="HOLD" if not n else "NEW" if n == 2 else "AUTO", scan=scan,
                           scanStart=start, inAt=scan, exit=departure, trip=trip, staffS=cost,
                           handed=None if n else 100, released=False, receiptProxy=None if not n else departure+90,
                           weightG=1000*(n or 1), declaredMm3=volume*M3, pieces=n or 1, tareG=n*30,
                           leadS=departure-start if n else None, leadA=departure-scan if n else None,
                           timeS=(departure-start <= 172800) if n else None,
                           timeA=(departure-scan <= 172800) if n else None,
                           actualDelivery=None, confirmedPenaltyFen=None, **item["fees"]))
    ops.append(["outside", "HANDOFF", 82, 90, 100, ["PORTER.1"]])
    left = dict(n=1, weightG=1000, declaredMm3=M3, allocatedS=68, staffS=10, costFen=78, **items["left"]["fees"])
    right = dict(n=1, weightG=2000, declaredMm3=6*M3, allocatedS=412, staffS=13, costFen=425, **items["right"]["fees"])
    third = dict(n=1, weightG=1000, declaredMm3=M3, allocatedS=240, staffS=10, costFen=250, **items["third"]["fees"])
    common = dict(stop="destination", actualArrival=None, promisedArrival=None, actualVehicleProfit=None,
                  reportedVehicleMargin=None, actualSafety=None, release=False)
    pair = dict(common, id="pair", orders=["left", "right"], units=["left.1", "right.1", "right.2"],
                exit=172820, mixed=True, timeS=True, timeA=False, tardyS=0, projection=dict(centered=True),
                declaredMm3=7*M3, account=dict(A=left, B=right, commonS=480, staffS=503))
    solo = dict(common, id="single", orders=["third"], units=["third.1"], exit=last, mixed=False,
                timeS=punctual, timeA=punctual, tardyS=int(not punctual), projection=dict(centered=projected),
                declaredMm3=M3, account=dict(A=None, B=third, commonS=240, staffS=250))
    ops.append(["pair", "ACCEPT", 172200, 172200, 172320, ["CARRIER.1", "INSPECTOR.1"]])
    for trip in (pair, solo):
        exit_at = trip["exit"]
        ops.extend([[trip["id"], "SECURE", exit_at-280, exit_at-280, exit_at-40, ["INSPECTOR.1"]],
                    [trip["id"], "EXIT", exit_at-40, exit_at-40, exit_at, []]])
    base = dict(n=4, shipped=3, transferred=1, newN=1, trips=2, mixed=1, centered=1+projected,
                onTimeS=2+punctual, onTimeA=1+punctual, allOnTime=1+punctual, staffS=773, unshippedS=20)
    arm = dict(people=people, roles=roles, ops=ops, units=units, orders=orders, trips=[pair, solo],
               summary=base.copy(), mix=True)
    alerts = dict(masked=1, beforeScanOver48=0, pendingBeyondS=0, newOnTimeS=1, newOnTimeA=1)
    report = dict(base=base, finance={}, recognized=_fees(1320426, 2070426), held=_fees(50000000, 70000000),
                  totalRegistration=_fees(51320426, 72070426), additionalStaffFen=753, alerts=alerts,
                  penaltyFen=None, netResultKnown=False, unrecognizedExternalCostFen=None,
                  gates=dict(realDispatch=False, observedPunctuality=None, actualProfit=None, delivered=None))
    details = dict(groups={}, quotes={})
    for m in (NET, GROSS):
        finance, quotes = {}, {}
        for owner in ("A", "B"):
            finance[owner], quotes[owner] = {}, {}
            for label in PRICES:
                quotes[owner][label], finance[owner][label] = _example(m, owner, label, projected, punctual)
        details["quotes"][m], report["finance"][m] = quotes, finance
    return arm, items, details, report, PRICES.copy()


@pytest.mark.parametrize("centered,timely", [(True, True), (False, False), (False, True), (True, False)])
def test_anonymous_recount(centered, timely):
    args = _case(projected=centered, punctual=timely)
    before = deepcopy(args)
    audit = audit_case(*args)
    assert audit == dict(args[0]["summary"], cells=16, quotes=32, feasibleQuotes=18,
                         allOnTimeA=int(timely), ops=18, units=4, jointBills=2, jointTrips=1,
                         arriveJointBills=0, arriveJointTrips=0)
    assert args == before
    # 中位报价下净额混合车的支付区间只有一个点，且不能按立方米整数费率结算。
    q = args[2]["quotes"][NET]["A"]["mid"]["pair"]
    assert q["pMinFen"] == q["pMaxFen"] == 130000
    assert not args[3]["finance"][NET]["A"]["mid"]["uniformAllShared"]["feasible"]


@pytest.mark.parametrize("path,change", [
    ((0, "ops", 0, 3), 11), ((0, "ops", 1, 3), 21), ((0, "ops", 2, 0), "unknown"),
    ((0, "ops", -1, 4), 172001), ((0, "ops", -5, 5), ["INSPECTOR.1", "INSPECTOR.1"]),
    ((0, "people", 0), "RFID"), ((0, "roles", "PORTER", "personS"), 35),
    ((0, "units", "right.1", "declaredMm3"), 2*M3), ((0, "orders", 0, "unitIds"), ["third.1"]),
    ((0, "orders", 0, "timeS"), False), ((0, "orders", 3, "timeA"), True),
    ((0, "orders", 3, "trip"), "pair"), ((0, "orders", 3, "handed"), 99),
    ((0, "orders", 3, "actualDelivery"), 0), ((0, "orders", 0, NET), True),
    ((0, "trips", 0, "units", 1), "right.2"), ((0, "trips", 1, "orders"), ["left"]),
    ((0, "trips", 0, "orders", 1), "outside"), ((0, "trips", 0, "timeA"), True),
    ((0, "trips", 0, "account", "A", "allocatedS"), 69), ((0, "trips", 1, "actualVehicleProfit"), 0),
    ((0, "summary", "n"), 3), ((1, "outside", "fees", GROSS), 0), ((1, "right", "side"), "A"),
    ((2, "quotes", NET, "A", "mid", "pair", "pMinFen"), 129999),
    ((2, "quotes", GROSS, "B", "high", "pair", "pMaxFen"), 999922),
    ((2, "quotes", NET, "B", "high", "pair", "maxCFen"), 730000),
    ((2, "quotes", NET, "B", "low", "pair", "actualDirectPass"), False),
    ((2, "quotes", GROSS, "A", "low", "single", "owner"), "A"),
    ((2, "quotes", NET, "A", "zero", "single", "maxCFen"), 0),
    ((2, "quotes", GROSS, "B", "low"), {}), ((3, "gates", "actualProfit"), 0),
    ((3, "penaltyFen"), 0), ((3, "recognized", NET), 51320426), ((3, "held", NET), 0),
    ((3, "base", "n"), 3), ((3, "alerts", "masked"), 0),
    ((3, "finance", NET, "A", "mid", "arriveJointBills"), 1),
    ((3, "finance", NET, "A", "mid", "jointBills"), 3),
    ((3, "finance", NET, "A", "mid", "partialOperatingFen"), -140327),
    ((3, "finance", NET, "A", "mid", "uniformAllShared", "feasible"), True),
    ((4, "mid"), 729999),
])
def test_mutations_fail_without_exposing_identifiers(path, change):
    args = _case()
    node = args
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = change
    with pytest.raises(ValueError) as caught:
        audit_case(*args)
    assert "right.1" not in str(caught.value)


def test_missing_or_extra_keys_and_repeated_tickets():
    args = _case()
    del args[1]["outside"]
    with pytest.raises(ValueError):
        audit_case(*args)
    args = _case()
    args[0]["orders"].append(args[0]["orders"][0])
    with pytest.raises(ValueError):
        audit_case(*args)
    args = _case()
    args[2]["quotes"][NET]["A"]["extra"] = {}
    with pytest.raises(ValueError):
        audit_case(*args)


def test_strict_contribution_even_at_zero_target():
    a = dict(costFen=20, declaredMm3=M3, netFreightFen=20)
    b = dict(costFen=30, declaredMm3=M3, netFreightFen=32)
    q = _cash(dict(A=a, B=b), NET, "A", 0, 0)
    assert q["feasible"] and (q["pMinFen"], q["pMaxFen"], q["maxCFen"]) == (1, 1, 0)
    q = _cash(dict(A=a, B=b), NET, "B", 0, 0)
    assert not q["feasible"] and q["additionalFen"] == 1 and q["maxCFen"] is None
    a[NET], b[NET] = 19, 0
    q = _cash(dict(A=a, B=b), NET, "B", 0, 0)
    assert not q["feasible"] and q["additionalFen"] == 33


def test_uniform_rate_rounding_with_fractional_volumes():
    half = dict(guestMm3=M3//2, pMinFen=1, pMaxFen=1, feasible=True)
    third = dict(guestMm3=M3//3, pMinFen=1, pMaxFen=1, feasible=True)
    assert _rates([half, third]) == dict(n=2, feasible=True, minRateFenM3=1, maxRateFenM3=2)
    assert _rates([half, dict(third, pMinFen=2, pMaxFen=2)])["feasible"] is False


def test_swapped_role_and_totals_are_not_independent_evidence():
    args = _case()
    arm = args[0]
    arm["ops"][0][-1] = ["EXPERT.1"]
    arm["roles"]["EXPERT"].update(personS=10, serviceS=10)
    arm["roles"]["PORTER"].update(personS=33, serviceS=33)
    with pytest.raises(ValueError, match="岗位"):
        audit_case(*args)


def test_small_integer_cashflows_against_exhaustive_postings():
    for a, b, ka, kb, goal in product(range(5), range(5), range(3), range(3), range(4)):
        account = dict(A=dict(costFen=ka, declaredMm3=M3, netFreightFen=a),
                       B=dict(costFen=kb, declaredMm3=M3, netFreightFen=b))
        deals = [(c, p) for c in range(a+b+1) for p in range(b+1)
                 if a+p-c >= goal and a+p-c-ka > 0 and b-p-kb > 0]
        for c in range(5):
            quote = _cash(account, NET, "A", c, goal)
            payments = [p for price, p in deals if price == c]
            assert quote["maxCFen"] == max((price for price, _ in deals), default=None)
            assert quote["pMinFen"] == min(payments, default=None)
            assert quote["pMaxFen"] == max(payments, default=None)
            assert quote["feasible"] is bool(payments)
            assert (quote["additionalFen"] == 0) is bool(payments)
