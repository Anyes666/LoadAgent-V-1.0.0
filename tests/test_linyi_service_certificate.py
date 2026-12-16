"""仅用合成票和手写位置核对账后证书。"""
from fractions import Fraction
from itertools import product
import json

import pytest

from experiments.linyi_service import certificate, relaxation


def _sample():
    truck = dict(mm=[550, 450, 3000], door_mm=[350, 2900], payload_g=100, limit_mm3=150_000_000)
    positions = [["unit0", 300, 100, 0], ["unit1", 300, 250, 0],
                 ["unit2", 150, 100, 0], ["unit3", 150, 250, 0]]
    units = {k: dict(id=k, mm=[100] * 3, liftMm=10, grossG=10) for k, *_ in positions}
    trip = dict(id="trip0", stop="point0", orders=["bill0", "bill1"], units=list(units),
                placements=positions, grossG=40, outerMm3=4_000_000, areaMm2=40_000)
    orders, keys = [], {}
    for i, net in enumerate((6, 4, 0)):
        key = f"bill{i}"
        fees = dict(netFreightFen=net, freightFen=10 if i < 2 else 0, settledLineFen=0)
        keys[key] = dict(fees=fees)
        orders.append(dict(id=key, stop="point0", lane="route0", trip="trip0" if i < 2 else None,
                           unitIds=list(units)[2*i:2*i+2], weightG=15,
                           declaredMm3=1_000_000 if i < 2 else 67_500_001,
                           netFreightFen=net, freightFen=fees["freightFen"]))
    arm = dict(orders=orders, trips=[trip], units=units)
    return arm, relaxation.records(arm, keys), truck, dict(mid=6), 4


def test_each_fixed_formula_bounds_every_small_subset():
    # 故意包含半分、多票余数合计跨整分和相同密度。
    for pairs in product(((0, 1), (1, 1), (3, 2), (6, 4), (9, 5)), repeat=3):
        floor = 5
        bounds = certificate._bounds(pairs, floor, 6, 3)
        expected = dict(zero=0, target=3, half=Fraction(9, 2), mid=6,
                        density=max(5 * r // a for r, a in pairs))
        assert bounds.keys() == expected.keys()
        for key, k in expected.items():
            surplus = sum(max(0, r - k * Fraction(a, floor)) for r, a in pairs)
            assert bounds[key]["twiceKFen"] == 2 * k
            assert bounds[key]["upperFen"] == int(k + surplus)
        for mask in product((0, 1), repeat=3):
            if sum(b * a for b, (_, a) in zip(mask, pairs)) <= floor:
                total = sum(b * r for b, (r, _) in zip(mask, pairs))
                assert all(total <= cell["upperFen"] for cell in bounds.values())


def test_each_group_takes_its_tightest_bound_before_the_group_maximum():
    groups = [[dict(expandedMm2=a, fees={"netFreightFen": 1}) for a in areas]
              for areas in ((10, 10), (1,))]
    result = certificate._single(groups, "netFreightFen", 10, 6, 4)
    assert result["upperFen"] == 1
    assert min(k["upperFen"] for k in result["bounds"].values()) == 2


def test_mixed_count_bounds_all_small_subsets_with_their_own_revenue():
    limits = dict(grossG=4, outerMm3=7, floorPrismMm3=9)
    for fees in product((0, 4, 5, 10), repeat=3):
        group = [dict(grossG=w, outerMm3=v, floorPrismMm3=p, fees={"netFreightFen": f})
                 for (w, v, p), f in zip(((1, 6, 6), (3, 2, 4), (2, 1, 8)), fees)]
        result = certificate._mixed([group], "netFreightFen", limits, 3, 2)
        q = result["quotes"]["mid"]
        for mask in product((0, 1), repeat=3):
            vehicles = sum(n * f for n, f in zip(mask, fees)) // 5
            if all(sum(n * r[axis] for n, r in zip(mask, group)) <= vehicles * cap
                   for axis, cap in limits.items()):
                assert sum(mask) <= q["possibleBillsUpper"]
                if all(mask):
                    assert q["wholeGroupBillsUpper"] == 3


def test_exact_fit_mixed_one_mm3_over_and_anonymity():
    args = _sample()
    before = json.dumps(args)
    data = certificate.audit(*args)
    assert json.dumps(args) == before
    assert all(name not in json.dumps(data) for name in ("point0", "route0", "bill0", "trip0", "unit0"))
    assert data["capacity"]["expandedFloorMm2"] == data["verified"]["maxTripExpandedMm2"] == 90_000
    assert data["verified"]["mixedDemand"] == dict(grossG=55, outerMm3=71_500_001,
                                                  floorPrismMm3=187_500_001)
    sent = data["sent"]["stop"]
    assert sent["netFreightFen"]["upperFen"] == 10
    assert sent["netFreightFen"]["groupsBelowMid"] == 0
    assert sent["settledLineFen"]["midGapFen"] == 10
    mixed = data["mixed"]["pool"]
    net = mixed["netFreightFen"]
    assert net["axes"] == dict(grossG=1, outerMm3=1, floorPrismMm3=2)
    q = net["quotes"]["mid"]
    assert (q["wholeGroupBillsUpper"], q["possibleBillsUpper"], q["excludedAtLeast"]) == (0, 2, 1)
    assert q["sumGroupGapFen"] == 10 and q["vehicleShortfall"] == 1
    assert mixed["freightFen"]["quotes"]["mid"]["wholeGroupBillsUpper"] == 3
    assert mixed["settledLineFen"]["quotes"]["mid"]["possibleBillsUpper"] == 0
    args[0]["orders"][2]["declaredMm3"] -= 1
    args[1][2]["declaredMm3"] -= 1
    exact = certificate.audit(*args)["mixed"]["pool"]["netFreightFen"]
    assert exact["requiredVehicles"] == 1 and exact["quotes"]["mid"]["possibleBillsUpper"] == 3


@pytest.mark.parametrize("axis,limit,need", [("payload_g", 40, "grossG"), ("limit_mm3", 70_000_000, "outerMm3")])
def test_payload_and_outer_volume_can_bind(axis, limit, need):
    args = _sample()
    args[0]["orders"][2]["declaredMm3"] -= 1
    args[1][2]["declaredMm3"] -= 1
    args[2][axis] = limit
    result = certificate.audit(*args)["mixed"]["lane"]["netFreightFen"]
    assert result["axes"][need] == result["requiredVehicles"] == 2
    assert result["quotes"]["mid"]["possibleBillsUpper"] == 2


@pytest.mark.parametrize("same_lane", [True, False])
def test_no_cross_group_surplus(same_lane):
    args = _sample()
    for held in (args[0]["orders"][-1], args[1][-1]):
        held.update(stop="point1", lane="route0" if same_lane else "route1")
    data = certificate.audit(*args)["mixed"]
    for level in ("stop", "lane", "pool"):
        separate = level == "stop" or (level == "lane" and not same_lane)
        q = data[level]["freightFen"]["quotes"]["mid"]
        assert q["globalGapFen"] == 0
        assert q["sumGroupGapFen"] == (10 if separate else 0)
        assert q["possibleBillsUpper"] == (2 if separate else 3)


@pytest.mark.parametrize("fault", [
    lambda arm, rows, truck: arm["trips"][0]["placements"][0].__setitem__(1, 299),
    lambda arm, rows, truck: arm["trips"][0]["placements"][1].__setitem__(2, 249),
    lambda arm, rows, truck: arm["trips"][0]["placements"][0].__setitem__(1, 301),
    lambda arm, rows, truck: arm["trips"][0]["placements"][0].__setitem__(3, 1),
    lambda arm, rows, truck: arm["trips"][0]["placements"].reverse(),
    lambda arm, rows, truck: arm["trips"][0]["orders"].reverse(),
    lambda arm, rows, truck: arm["trips"][0].update(grossG=39),
    lambda arm, rows, truck: arm["orders"][0].update(trip="wrong"),
    lambda arm, rows, truck: rows[0].update(areaMm2=1),
    lambda arm, rows, truck: rows[1].update(lane="wrong"),
    lambda arm, rows, truck: truck.update(payload_g=39),
    lambda arm, rows, truck: truck.update(limit_mm3=3_999_999),
])
def test_rejects_misaligned_or_overloaded_manifest(fault):
    args = _sample()
    fault(*args[:3])
    with pytest.raises(ValueError):
        certificate.audit(*args)
