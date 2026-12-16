"""以合成票、车厢和供给记录验证运输复算。"""

from copy import deepcopy

import pytest

from experiments.linyi_service.calendar_check import inspect_calendar


VEHICLE = dict(mm=[3000, 2000, 1600], door_mm=[1800, 1500], payload_g=1000, limit_mm3=8_000_000_000)
SCENARIO = dict(closeS=20, mix=True)
CALENDAR = dict(stepS=10, offers=2)


def _unit(key, gross):
    return dict(id=key, mm=[500, 500, 600], grossG=gross, liftMm=100)


def _bill(key, gross=100, side="A", stop="S", **changes):
    bill = dict(id=key, units=[_unit(f"{key}.1", gross)], side=side, stop=stop, kind="FORM", hard=False)
    return dict(bill, **changes)


def _order(key, ready, trip):
    return dict(id=key, ready=ready, trip=trip)


def _trip(ordinal, bills, close, slot, call):
    units = [u for bill in bills for u in bill["units"]]
    width = len(units) * 550 - 50
    left = (2000 - width) // 2
    return dict(id=f"V{ordinal:04d}", orders=[b["id"] for b in bills], units=[u["id"] for u in units],
                stop=bills[0]["stop"], placements=[[u["id"], 1250, left + 550 * i, 0] for i, u in enumerate(units)],
                depthMm=500, grossG=sum(u["grossG"] for u in units), outerMm3=150_000_000 * len(units),
                close=close, slot=slot, call=call)


def _inspect(orders, bills, trips, scenario=SCENARIO, calendar=CALENDAR):
    return inspect_calendar(orders, bills, trips, scenario, VEHICLE, calendar)


def test_close_ties_destinations_two_sources_and_supply_expiry():
    a, b, c, d, e, f, g = (
        _bill("a", 300), _bill("b", 700, side="B", kind="AUTO"), _bill("c", stop="T"),
        _bill("d"), _bill("e", 200), _bill("f"), _bill("g"),
    )
    bills = [b, f, a, d, e, c, g]
    orders = [_order("g", 60, "V0005"), _order("c", 1, "V0002"), _order("b", 0, "V0001"),
              _order("a", 0, "V0001"), _order("e", 2, "V0003"), _order("f", 20, "V0004"),
              _order("d", 3, "V0003")]
    trips = [_trip(1, [a, b], 20, 2, 20), _trip(2, [c], 20, 3, 20), _trip(3, [e, d], 20, 4, 30),
             _trip(4, [f], 40, 6, 40), _trip(5, [g], 80, 14, 80)]
    before = deepcopy((orders, bills, trips))
    projection = _inspect(orders, bills, trips)
    assert list(projection) == [t["id"] for t in trips]
    assert projection["V0001"] == dict(xMm=1500, yMm=1110, dxMm=0, dyMm=110, centered=True,
                                      assumption="UNIFORM_UNIT_MASS", safetyCertified=False)
    assert (orders, bills, trips) == before


def test_single_source_mode_reuses_only_same_source_and_destination():
    a, b, c = _bill("a"), _bill("b", side="B"), _bill("c")
    orders = [_order("a", 0, "V0001"), _order("b", 1, "V0002"), _order("c", 2, "V0001")]
    trips = [_trip(1, [a, c], 20, 2, 20), _trip(2, [b], 20, 3, 20)]
    assert len(_inspect(orders, [a, b, c], trips, dict(SCENARIO, mix=False))) == 2
    with pytest.raises(ValueError, match="车次总数"):
        _inspect(orders, [a, b, c], trips)


def test_earlier_same_group_trip_is_not_backfilled():
    a, b, c = _bill("a", 600), _bill("b", 700), _bill("c", 350)
    orders = [_order("a", 0, "V0001"), _order("b", 0, "V0002"), _order("c", 0, "V0003")]
    trips = [_trip(1, [a], 20, 2, 20), _trip(2, [b], 20, 3, 20), _trip(3, [c], 20, 4, 30)]
    assert len(_inspect(orders, [a, b, c], trips)) == 3
    with pytest.raises(ValueError, match="车次总数"):
        _inspect(orders, [a, b, c], [_trip(1, [a, c], 20, 2, 20), trips[1]])


def test_overflow_into_next_close_window_uses_global_cursor():
    bills = [_bill(key, gross=1000) for key in "abcdef"]
    orders = [_order(b["id"], 0 if i < 5 else 20, f"V{i + 1:04d}") for i, b in enumerate(bills)]
    calendar_rows = [(20, 2, 20), (20, 3, 20), (20, 4, 30), (20, 5, 30), (20, 6, 40), (40, 7, 40)]
    trips = [_trip(i, [b], close, slot, call)
             for i, (b, (close, slot, call)) in enumerate(zip(bills, calendar_rows), 1)]
    assert len(_inspect(orders, bills, trips)) == 6


def test_projection_miss_is_reported_for_a_valid_entire_order():
    bill = _bill("a", units=[_unit("a.1", 950), _unit("a.2", 50)])
    result = _inspect([_order("a", 0, "V0001")], [bill], [_trip(1, [bill], 20, 2, 20)])
    assert result["V0001"]["dyMm"] == -247.5
    assert result["V0001"]["centered"] is False
    bill["units"][1]["grossG"] = 51
    with pytest.raises(ValueError, match="无法按固定顺序整票装入"):
        _inspect([_order("a", 0, "V0001")], [bill], [_trip(1, [bill], 20, 2, 20)])


def test_hard_or_unitless_orders_are_excluded_only_if_unsent():
    bills = [_bill("a", hard=True), _bill("b", units=[])]
    orders = [_order("a", None, None), _order("b", None, None)]
    assert _inspect(orders, bills, []) == {}
    for i in (0, 1):
        invalid = deepcopy(orders)
        invalid[i]["trip"] = "V0001"
        with pytest.raises(ValueError, match="硬拦截或无货票"):
            _inspect(invalid, bills, [])


@pytest.mark.parametrize("changes", [dict(ready=None), dict(trip=None), dict(ready=-1), dict(ready=False)])
def test_every_eligible_order_must_be_ready_and_assigned(changes):
    with pytest.raises(ValueError, match="缺失有效齐货或发运"):
        _inspect([dict(_order("a", 0, "V0001"), **changes)], [_bill("a")], [])


@pytest.mark.parametrize("changes", [
    dict(id="V0002"), dict(stop="T"), dict(orders=["a", "a"]), dict(units=["b.1"]),
    dict(close=30), dict(call=30), dict(slot=3), dict(depthMm=501), dict(outerMm3=150_000_000.0),
    dict(grossG=99), dict(placements=[["a.1", 1251, 750, 0]]), dict(placements=[["a.1", 1250, 750, False]]),
])
def test_malformed_manifest_is_rejected(changes):
    bill = _bill("a")
    trip = dict(_trip(1, [bill], 20, 2, 20), **changes)
    with pytest.raises(ValueError):
        _inspect([_order("a", 0, "V0001")], [bill], [trip])


def test_record_identity_is_unique_and_linked_both_ways():
    a, b = _bill("a"), _bill("b", units=[_unit("a.1", 100)])
    order = _order("a", 0, "V0001")
    trip = _trip(1, [a], 20, 2, 20)
    with pytest.raises(ValueError, match="记录键缺失或重复"):
        _inspect([order, order], [a], [trip])
    with pytest.raises(ValueError, match="记录键缺失或重复"):
        _inspect([order], [a], [trip, trip])
    with pytest.raises(ValueError, match="同一装车单元"):
        _inspect([order, _order("b", 0, "V0001")], [a, b], [trip])
    with pytest.raises(ValueError, match="未一一对应"):
        _inspect([order], [a, b], [trip])
    with pytest.raises(ValueError, match="车次、站点"):
        _inspect([dict(order, trip="V0002")], [a], [trip])
