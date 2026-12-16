"""仅构造准入所需的账本切片，不运行整仓或读取业务数据。"""
from copy import deepcopy

import pytest

from experiments.linyi_operations.admission import verify


def _fixture(rows):
    """各行依次为票、触发工序、排队秒、预留秒、逐单元的存位号及交接结束秒。"""
    tickets, orders, ops, locks, trips = [], [], [], [], []
    for key, step, queued, reserved, holds in rows:
        auto = step == "SCAN"
        kind = "HOLD" if not step else ("AUTO" if auto else "FORM")
        carrier = "PALLET" if auto else "BAG"
        units = [dict(id=f"{key}.{i+1}", carrier=carrier) for i in range(len(holds))]
        trip = "T" + key if holds else None
        tickets.append(dict(id=key, kind=kind, reentry=step == "REPACK", units=units))
        orders.append(dict(id=key, kind=kind, reentry=step == "REPACK", queueAt=queued, reserved=reserved, trip=trip))
        if not holds:
            continue
        ops.append([key, step, queued-1, queued-1, queued, []])
        trips.append(dict(id=trip, units=[u["id"] for u in units]))
        for unit, (slot, end) in zip(units, holds):
            locks.append([unit["id"], f"STAGE.{slot}", reserved, end])
            ops.append([trip, "PRESENT" if auto else "FORM_PRESENT", end-1, end-1, end, []])
    params = dict(stock={"PALLET": 2, "BAG": 1}, stockS=10, stageCount=2, pools={"STAGE": 2}, maxS=100)
    payload = dict(params=params, tickets=[dict(id=t["id"]) for t in tickets], variants={"return": tickets})
    sc = dict(id="RETURN", branch="return")
    result = dict(id="RETURN", last=20, release=False, ops=sorted(ops, key=lambda row: row[3]),
                  orders=orders, trips=trips, locks=sorted(locks, key=lambda row: row[3]),
                  stock=[[0, "PALLET", 2, 2, "SUPPLY"], [0, "BAG", 1, 1, "SUPPLY"]])
    return payload, sc, result


def _blocked():
    p, sc, result = _fixture([
        ("A", "SCAN", 2, 2, [(1, 6), (2, 8)]),
        ("B", "SCAN", 3, 10, [(1, 13), (2, 14)]),
        ("C", "REVIEW", 4, 6, [(1, 9)]),
        ("D", "REPACK", 5, 13, [(1, 17)]),
        ("E", None, None, None, []),
    ])
    result["stock"] += [
        [2, "PALLET", -2, 0, "A"], [6, "BAG", -1, 0, "C"],
        [10, "PALLET", 2, 2, "SUPPLY"], [10, "BAG", 1, 1, "SUPPLY"], [10, "PALLET", -2, 0, "B"],
        [13, "BAG", -1, 0, "D"], [20, "PALLET", 2, 2, "SUPPLY"], [20, "BAG", 1, 1, "SUPPLY"],
    ]
    return p, sc, result


def test_oldest_feasible_bypass_partial_release_and_exclusive_wait_seconds():
    # B 比 C 先排入，但在第 6 秒放出的一个空位容不下 B。第 10 秒 B 优先于 D。
    args = _blocked()
    original = deepcopy(args)
    audit = verify(*args)
    assert args == original
    assert audit == dict(status="PASS", orders=5, shipped=4, units=6, stagePeak=2, queuedOrders=3,
                         queuedPeak=3, waitSumS=17, waitMaxS=8,
                         blockedOrderSeconds=dict(stageOnly=6, stockOnly=3, both=8),
                         closingStock={"PALLET": 2, "BAG": 1}, supplyRows=6, lastSupplyS=20)


def test_same_second_uses_callback_registration_order_across_families():
    p, sc, result = _fixture([("Z", "REPACK", 5, 5, [(1, 8)]), ("A", "SCAN", 5, 5, [(2, 9)])])
    result["orders"].reverse()
    result["stock"] += [[5, "BAG", -1, 0, "Z"], [5, "PALLET", -1, 1, "A"],
                        [10, "PALLET", 1, 2, "SUPPLY"], [10, "BAG", 1, 1, "SUPPLY"]]
    assert verify(p, sc, result)["waitSumS"] == 0
    result["ops"][:2] = reversed(result["ops"][:2])
    with pytest.raises(ValueError, match="领用顺序"):
        verify(p, sc, result)


def test_cannot_skip_earlier_feasible_even_if_balances_and_locks_match():
    p, sc, result = _blocked()
    # D 早于 C，二者只需一个 BAG。原库存和锁仍然守恒，原准入顺序已经错误。
    result["orders"][3]["queueAt"] = 3
    result["ops"][3][2:5] = [2, 2, 3]
    result["ops"].sort(key=lambda op: op[3])
    with pytest.raises(ValueError, match="排队顺序"):
        verify(p, sc, result)


def test_final_reservation_exactly_on_refill_requires_next_full_topup():
    p, sc, result = _fixture([("A", "SCAN", 10, 10, [(1, 11)])])
    result["stock"] += [[10, "PALLET", -1, 1, "A"], [20, "PALLET", 1, 2, "SUPPLY"]]
    assert verify(p, sc, result)["lastSupplyS"] == 20
    result["stock"].pop()
    with pytest.raises(ValueError, match="补库"):
        verify(p, sc, result)
    result["last"] = 19
    with pytest.raises(ValueError, match="清场"):
        verify(p, sc, result)


def test_only_hold_no_withdrawals_or_zero_topups():
    p, sc, result = _fixture([("A", None, None, None, [])])
    audit = verify(p, sc, result)
    assert audit["shipped"] == audit["waitMaxS"] == audit["stagePeak"] == audit["lastSupplyS"] == 0
    result["stock"].append([10, "PALLET", 0, 2, "SUPPLY"])
    with pytest.raises(ValueError, match="多余"):
        verify(p, sc, result)


@pytest.mark.parametrize("fault", [
    "base", "period", "held", "queue", "reentry", "late", "lease", "release", "duplicate", "slot",
    "stock_balance", "split", "topup", "out_of_order", "false_quantity", "extra", "wrong_trip",
])
def test_tampered_evidence_fails_closed(fault):
    p, sc, x = _blocked()
    if fault == "base":
        sc["id"] = x["id"] = "BASE"
    elif fault == "period":
        p["params"]["stockS"] = 0
    elif fault == "held":
        x["orders"][-1]["reserved"] = 6
    elif fault == "queue":
        x["orders"][3]["queueAt"] = 4
    elif fault == "reentry":
        x["ops"][3][1] = "REVIEW"
    elif fault == "late":
        x["orders"][2]["reserved"] = x["locks"][2][2] = x["stock"][3][0] = 7
    elif fault == "lease":
        x["locks"].pop()
    elif fault == "release":
        x["locks"][0][3] += 1
    elif fault == "duplicate":
        x["locks"].append(x["locks"][0])
    elif fault == "slot":
        x["locks"][1][1] = "STAGE.1"
    elif fault == "stock_balance":
        x["stock"][2][3] = 1
    elif fault == "split":
        x["stock"][2:3] = [[2, "PALLET", -1, 1, "A"], [2, "PALLET", -1, 0, "A"]]
    elif fault == "topup":
        x["stock"].pop(5)
    elif fault == "out_of_order":
        x["stock"][5:7] = reversed(x["stock"][5:7])
    elif fault == "false_quantity":
        x["stock"][1][2] = True
    elif fault == "extra":
        x["stock"].append(False)
    elif fault == "wrong_trip":
        x["trips"][0]["units"].reverse()
    with pytest.raises(ValueError):
        verify(p, sc, x)
