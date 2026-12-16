import json
from itertools import combinations
from math import prod

import pytest

from experiments.linyi_calibration.ceiling import audit


def truck(model="M", *, payload=10, cost=10_000, length=1_300, cube=900_000_000):
    return dict(model=model, source="CONTRACT", cost_fen=cost, payload_g=payload,
                mm=[length, 600, 600], door_mm=[500, 500], limit_mm3=cube)


def bill(i, *, gross=2, mm=(300, 400, 200), net=150_000, total=155_000,
         bulk=True, solo=True, stop="private-stop", lane="private-lane"):
    return dict(id=f"private-ticket-{i}", lane=lane, stop=stop, bulk=bulk, solo=solo,
                netFreightFen=net, freightFen=total,
                units=[dict(mm=list(mm), grossG=gross, liftMm=50)])


def cell(rows, vehicle=None):
    return audit(rows, [vehicle or truck()])["scenarios"]["solo"]["stop"]["models"]["M"]


def test_grouping_equality_and_private_identifiers():
    rows = [bill(1), bill(2, stop="private-other"), bill(3, lane="private-2", bulk=False),
            dict(bill(4, bulk=False, solo=False), units=[])]
    report = audit(rows, [truck(), dict(source="SLOT"), dict(source="HIRED")])
    assert "private" not in json.dumps(report)
    assert report["orderCount"] == 4
    bulk, solo = (report["scenarios"][key] for key in ("bulk", "solo"))
    assert (bulk["orderCount"], solo["orderCount"]) == (2, 3)
    assert (bulk["stop"]["groupCount"], bulk["lane"]["groupCount"]) == (2, 1)
    assert set(bulk["lane"]["models"]) == {"M"}
    assert bulk["stop"]["anyModel"]["freightFen"]["ruledOut"] == 2
    assert bulk["lane"]["anyModel"]["netFreightFen"]["ruledOut"] == 1
    assert bulk["lane"]["anyModel"]["freightFen"]["notRuledOut"] == 1
    assert solo["stop"]["anyModel"]["freightFen"]["maxMarginUpperFen"] == 300_000
    assert solo["lane"]["anyModel"]["freightFen"]["notRuledOut"] == 1


def test_cross_model_union_uses_paired_cost_and_deduplicates_groups():
    rows = [bill(1, gross=8, net=350_000), bill(2, stop="private-2", net=450_000)]
    fleet = [truck("light", payload=3, cost=5_000), truck("large", cost=60_000)]
    result = audit(rows, fleet)["scenarios"]["solo"]["stop"]
    assert result["models"]["light"]["eligibleOrders"] == 1
    assert result["models"]["large"]["eligibleOrders"] == 2
    assert result["anyModel"]["netFreightFen"]["notRuledOut"] == 1
    one = audit(rows[:1], fleet)["scenarios"]["solo"]["stop"]["anyModel"]["netFreightFen"]
    assert one["maxUpperFen"] == 350_000 and one["maxMarginUpperFen"] == 290_000
    assert one["ruledOut"] == 1


@pytest.mark.parametrize("invalid", [
    bill(2, mm=(300, 401, 100)),  # 不允许旋转
    bill(2, mm=(1001, 100, 100)),
    bill(2, mm=(100, 100, 451)),  # 加举升超过门高
    bill(2, gross=11),
    dict(bill(2), units=bill(2, mm=(480, 400, 100))["units"] * 2),  # 两具含间隙超长
])
def test_whole_ticket_necessary_filter(invalid):
    result = cell([bill(1, mm=(1000, 400, 450)), invalid])
    assert result["eligibleOrders"] == 1
    assert result["netFreightFen"]["maxUpperFen"] == 150_000


@pytest.mark.parametrize(("vehicle", "axis"), [
    (truck(payload=8), "grossG"),
    (truck(payload=16, cube=24_000_000), "outerMm3"),
    (truck(payload=16, length=950), "paddedFloorMm2"),
])
def test_enumerated_legal_whole_ticket_revenue_does_not_exceed_bound(vehicle, axis):
    # 极小例各具占满有效门宽，只能纵向相邻。枚举整票子集，无需排位搜索。
    rows = [bill(1, gross=5, mm=(250, 400, 100), net=213_433, total=225_111),
            bill(2, gross=4, mm=(200, 400, 200), net=113_333, total=187_665),
            bill(3, gross=3, mm=(150, 400, 200), net=132_121, total=132_123),
            bill(4, gross=2, mm=(100, 400, 100), net=79_777, total=185_001)]
    rows[-1]["units"] *= 2
    result = cell(rows, vehicle)
    legal = []
    for n in range(1, len(rows) + 1):
        for subset in combinations(rows, n):
            units = [u for b in subset for u in b["units"]]
            if (sum(u["grossG"] for u in units) <= vehicle["payload_g"]
                    and sum(prod(u["mm"]) for u in units) <= vehicle["limit_mm3"]
                    and sum(u["mm"][0] for u in units) + 50 * (len(units) - 1) <= vehicle["mm"][0] - 300):
                legal.append(subset)
    assert any(len(subset) > 1 for subset in legal)
    for key in ("netFreightFen", "freightFen"):
        upper = result[key]["maxUpperFen"]
        assert max(sum(b[key] for b in subset) for subset in legal) <= upper
        assert upper == result[key]["maxByBoundFen"][axis] < sum(b[key] for b in rows)


def test_exact_fen_rounding_duplicate_and_empty_inputs():
    high = 2**60
    rows = [bill(1, net=high, gross=7), bill(2, net=high - 5, gross=8)]
    assert cell(rows)["netFreightFen"]["maxUpperFen"] == high + (high - 5) * 3 // 8
    with pytest.raises(ValueError, match="duplicate template"):
        cell(rows * 2)
    with pytest.raises(ValueError, match="CONTRACT"):
        audit(rows, [])
    with pytest.raises(ValueError, match="integer"):
        cell([bill(1, gross=True)])
    assert cell([])["netFreightFen"]["maxUpperFen"] is None
