"""仅使用手构订单，独立给出先知期望值。"""
import json
from math import prod

import pytest

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_rolling_v1 import oracle


CLOCK = dict(ready=1800, due=172800, step=14400, response=1800, gate=45, work=415, each=30)
TRUCK = Vehicle(60, 25, 30, 1259500)


def _box(mass, dims=(10, 10, 20), bearing=0):
    return Kind(*dims, mass*100, 0, bearing)


def _case(count, *boxes):
    kinds, orders, ledger = {}, {}, {}
    for i, box in enumerate(boxes, 1):
        k = next((j for j, value in kinds.items() if value == box), i)
        kinds[k] = box
        orders[i] = {k: 1}
        ledger[i] = (1, box.mass100, prod(box[:3]))
    return Case(TRUCK, count, kinds, orders, ledger)


def _solve(case, scans, **override):
    clock = {**CLOCK, **override}
    results = oracle.solve(case, scans, 1, clock)
    out = json.loads(json.dumps(results, allow_nan=False))
    for result in out.values():
        proof = result["proof"]
        assert len(proof["table"]) == proof["states"]
        assert proof["table"][-1][-1] == result["upper_bound"]
        if result["upper_bound"] is None:
            assert not result["trace"]
            continue
        plans = {tuple(row["orders"]): row["layout"] for row in proof["manifests"]}
        sent, slots, waits = set(), set(), []
        free = 0
        for event in result["trace"]:
            assert event["budget"] == case.count-len(slots)
            ids = event["sent"]
            if ids:
                assert event["slot"] not in slots and sent.isdisjoint(ids)
                check_layout(case, ids, plans[tuple(ids)])
                slots.add(event["slot"])
                sent.update(ids)
                t = event["slot"]*clock["step"]
                free = max(t+1845, free)+415+clock["each"]*len(ids)
                assert free == event["exit"]
                for i in ids:
                    assert scans[i-1]+1800 <= t and free <= scans[i-1]+clock["due"]
                    waits.append(free-scans[i-1])
            assert event["left"] == sorted(set(case.customers)-sent)
        assert sent == set(case.customers) and len(slots) <= case.count
        assert result["upper_bound"] == [len(slots), sum(waits), max(waits, default=0)]
    return out


@pytest.mark.parametrize("scans, first", [((3600, 4200, 4800, 13500), "SEND"),
                                           ((3600, 12900, 13200, 13500), "WAIT")])
def test_change_arrivals_changes_first_action(scans, first):
    a, b = _box(5000, (39, 12, 30)), _box(5000, (36, 13, 30))
    result = _solve(_case(2, a, a, b, b), scans)
    for mode in ("restricted", "expanded"):
        row = result[mode]
        assert row["status"] == "OPTIMAL" and row["lower_bound"] == row["score"][0] == 2
        assert row["trace"][1]["action"] == first
        assert [e["sent"] for e in row["trace"] if e["sent"]] == [[1, 3], [2, 4]]
        if first == "WAIT":
            assert row["trace"][1]["u"] == [1, 2]
            assert row["trace"][2]["waited"] == 1


@pytest.mark.parametrize("width, first, trips", [(1, "WAIT", 1), (15, "SEND", 2)])
def test_only_oracle_can_see_later_width(width, first, trips):
    a = _box(1000, (60, 10, 30))
    b = _box(1000, (60, width, 30))
    results = _solve(_case(2, a, a, b), (3600, 13500, 18000))
    event = results["restricted"]["trace"][1]
    assert event["action"] == first and event["u"] == [1, 2]
    assert event["ready"] == [1] and event["pending"] == [2]
    assert all(v["score"][0] == trips for v in results.values())
    if width == 15:
        send, wait = event["alternatives"]
        assert wait["score"][1]-send["score"][1] == 28800


def test_quota_and_wait_witness_do_not_reserve_next_manifest():
    case = _case(2, _box(5000), _box(7000), _box(7000))
    trip = _solve(case, (3600, 12900, 13500))["restricted"]["trace"][1]
    assert trip["action"] == "WAIT" and trip["alternatives"][0]["score"] is None
    case = _case(2, *map(_box, [2000, 8000, 2000, 2000, 2000]))
    # 先发甲乙的等待更短。假设主动等，下班四票清单的离场时刻应参与比较。
    result = _solve(case, (3600, 4200, 12900, 13200, 13500))["restricted"]
    event = result["trace"][1]
    assert event["u"] == [1, 2, 3] and event["sent"] == [1, 2]
    assert event["alternatives"][1]["score"][1] == 4*(28800+2380)+43200+2290-47400


def test_wait_requires_s0_even_if_s1_can_grow():
    case = _case(2, *map(_box, [4000, 7000, 3000, 4000]))
    event = _solve(case, (0, 0, 0, 13500))["expanded"]["trace"][1]
    assert event["s0"] == [1, 2] and event["s1"] == [1, 3] and event["u"] == []
    assert [a["action"] for a in event["alternatives"]] == ["SEND", "SEND"]


def test_third_same_size_manifest_saves_six_ticket_case():
    case = _case(2, *map(_box, [2000, 1000, 5000, 5000, 5000, 4000]))
    result = _solve(case, (0,)*6)
    assert result["restricted"]["status"] == "INFEASIBLE"
    expanded = result["expanded"]
    assert expanded["score"] == [2, 3*(14400+28800+2*2350), 28800+2350]
    assert expanded["trace"][1]["sent"] == [1, 3, 4]
    assert result["physical"]["score"] < expanded["score"]


def test_physical_may_idle_without_any_visible_pending_ticket():
    case = _case(1, _box(1000), _box(1000))
    result = _solve(case, (0, 14401))
    assert result["physical"]["trace"][1]["action"] == "IDLE"
    assert result["physical"]["score"] == [1, 2*31120-14401, 31120]
    assert all(result[k]["status"] == "INFEASIBLE" for k in ("expanded", "restricted"))


def test_ties_and_dock_carry_over():
    case = _case(2, _box(7000), _box(7000))
    result = _solve(case, (0, 0), each=15000)
    assert result["physical"]["trace"][1]["optimal_indices"] == [0, 1]
    for row in result.values():
        assert row["score"] == [2, 31660+47075, 47075]


def test_exact_deadline_and_interval_conflict():
    single = _case(1, _box(1000))
    assert _solve(single, (0,), due=16690)["physical"]["score"] == [1, 16690, 16690]
    late = _solve(single, (0,), due=16689)["physical"]
    assert late["status"] == "INFEASIBLE" and late["bounds"]["empty_windows"] == [1]
    case = _case(2, _box(7000), _box(7000))
    row = _solve(case, (0, 0), due=16690)["physical"]
    assert row["status"] == "INFEASIBLE"
    assert row["bounds"]["conflicts"] == [dict(start=1, end=1, orders=[1, 2], need=2, limit=1)]


def test_bearing_exact_cross_ticket_pairing_and_geometry_conflict():
    pairable = _box(1000, (40, 25, 15), 10**7)
    row = _solve(_case(1, pairable, pairable), (0, 0))["physical"]
    assert row["bounds"]["floor"] == row["score"][0] == 1
    weak = pairable._replace(bearing7=10**7-1)
    row = _solve(_case(1, weak, weak), (0, 0))["physical"]
    assert row["bounds"]["floor"] == 2 and row["status"] == "INFEASIBLE"
    a, b = _box(1000, (30, 25, 30)), _box(1000, (50, 15, 30))
    row = _solve(_case(1, a, b), (0, 0))["physical"]
    assert row["lower_bound"] == 1 and row["status"] == "INFEASIBLE"
    assert row["proof"]["manifests"][0]["reason"] == "NO_PACKING"


@pytest.mark.parametrize("budget", [1, 2])
def test_unknown_geometry_never_proves_physical_infeasibility(monkeypatch, budget):
    check = oracle.checker.check

    def uncertain(group, *args):
        if len(group) == 2:
            return oracle.checker.Result("UNRESOLVED", "UNRESOLVED", "CP_SAT", {}, None, 0, {}, {})
        return check(group, *args)

    monkeypatch.setattr(oracle.checker, "check", uncertain)
    result = _solve(_case(budget, _box(1000), _box(1000)), (0, 0))
    p, r = result["physical"], result["restricted"]
    assert p["status"] == "UNKNOWN" and p["score"] is None
    assert p["proof"]["unresolved"] == r["proof"]["unresolved"] == [[1, 2]]
    assert r["proof"]["scope"] == "CHECKER_ADMITTED_RESTRICTED"
    assert p["upper_bound"] == r["score"]
    assert r["status"] == ("INFEASIBLE" if budget == 1 else "OPTIMAL")


def test_zero_tickets_quota_and_validation():
    assert all(row["score"] == [0, 0, 0] for row in _solve(_case(0), ()).values())
    assert _solve(_case(0, _box(1000)), (0,))["restricted"]["status"] == "INFEASIBLE"
    with pytest.raises(ValueError, match="六票"):
        _solve(_case(7, *([_box(1000)]*7)), (0,)*7)
    with pytest.raises(ValueError, match="登记秒"):
        _solve(_case(2, _box(1000), _box(1000)), (1, 0))
