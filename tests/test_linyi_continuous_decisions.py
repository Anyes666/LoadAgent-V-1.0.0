"""合成到货、齐货和车次记录。不调用原生引擎。"""
from copy import deepcopy
from math import prod

import pytest

from experiments.linyi_continuous import decisions


H = 3600
TRUCK = dict(mm=[3000, 2000, 1600], door_mm=[1800, 1500], payload_g=1000,
             limit_mm3=8_000_000_000, quantity=1, turn_s=3000, source="CONTRACT",
             cost_fen=100_000, slot_cost_fen=None)


def order(stop="a", *, fit=(1,), mass=100, mm=(500, 800, 600), net=0):
    unit = dict(id="u", mm=list(mm), grossG=mass, liftMm=100, carrier="PALLET",
                first=1, last=1, pieces=1, times=dict(POSITION=8, PRESENT=23, LOAD=41))
    return dict(kind="AUTO", hard=False, units=[unit], pieces=1, stop=stop, fit=list(fit),
                area=mm[0] * mm[1], mass=mass, cube=prod(mm), netFreightFen=net)


def case(templates, trips, *, fleet=(TRUCK,), refs=None, ready=None, scans=None):
    if refs is None:
        refs = range(len(templates))
    payload = dict(stream=[[0, ref] for ref in refs], templates=templates, fleet=list(fleet))
    rows = [[0, scans[i] if scans else 0, 0, 0, 0, 0, ready[i] if ready else 0, -1, -1]
            for i in range(len(refs))]
    result = dict(tickets=rows, trips=[])
    for k, (t, token, ids, why) in enumerate(trips):
        result["trips"].append(dict(call=t, token=token, ids=ids, why=why, end=t + 600))
        for i in ids:
            rows[i][7:9] = [k, t + 600]
    return payload, result


def test_sorted_ready_stop_priority_one_call_per_stop_and_resource_turnaround():
    # 0 号票在 1、2 号后齐货，同一整点按到货序调用两个资源。2 号不能本轮再叫。
    truck = dict(TRUCK, quantity=3, payload_g=100)
    payload, result = case([order(), order("b"), order(fit=(0,))], [
        (H, 0, [0], "FIFO"), (H, 1, [1], "FIFO"), (2*H, 0, [2], "FIFO")],
        fleet=[truck], refs=[0, 1, 0, 2], ready=[H, 5, 4, -1])
    before = deepcopy((payload, result))
    report = decisions.verify(payload, "B0", result)
    assert (payload, result) == before
    assert report == dict(arm_id="B0", calls=3, tickets=3, reasons={"FIFO": 3},
                          decision_rounds=3, station_checks=3, no_vehicle=0, held=0)
    payload["fleet"][0]["turn_s"] += 1
    with pytest.raises(ValueError):
        decisions.verify(payload, "B0", result)
    result["trips"][2]["token"] = 2
    decisions.verify(payload, "B0", result)


def test_count_no_vehicle_until_next_eligible_round_including_new_station():
    payload, result = case([order(), order("b"), order("c")], [
        (0, 0, [0], "FIFO"), (4*H, 0, [1], "FIFO"), (8*H, 0, [2], "FIFO")],
        fleet=[dict(TRUCK, turn_s=3*H)], ready=[0, 0, H+1])
    report = decisions.verify(payload, "B0", result)
    assert report["no_vehicle"] == 4 + 6
    assert report["station_checks"] == 13


def test_timed_no_future_or_unready_head_blocking():
    payload, result = case([order()], [
        (0, 0, [1], "TIMED"), (12*H, 0, [2, 3], "TIMED"), (24*H, 0, [0], "TIMED")],
        refs=[0]*4, ready=[12*H+1, 0, 12*H, 1])
    assert decisions.verify(payload, "B1", result)["reasons"] == {"TIMED": 3}
    result["trips"][1]["call"] -= H
    with pytest.raises(ValueError):
        decisions.verify(payload, "B1", result)


@pytest.mark.parametrize("small", [
    dict(payload_g=199), dict(limit_mm3=479_999_999),
    dict(mm=[2500, 2000, 1600], payload_g=199),
])
def test_whole_queue_selection_then_smallest_and_token_tie(small):
    fleet = [dict(TRUCK, **small), dict(TRUCK, quantity=2), dict(TRUCK, mm=[4500, 2000, 1600])]
    payload, result = case([order(fit=(1, 1, 1))], [(0, 1, [0, 1], "FIFO")],
                           refs=[0]*2, fleet=fleet)
    decisions.verify(payload, "B0", result)
    result["trips"][0]["token"] = 2
    with pytest.raises(ValueError):
        decisions.verify(payload, "B0", result)


def test_largest_available_when_none_covers_queue_fit_is_by_model():
    fleet = [dict(TRUCK, quantity=2, payload_g=100),
             dict(TRUCK, mm=[4000, 2000, 1600], payload_g=100),
             dict(TRUCK, mm=[5000, 2000, 1600])]
    payload, result = case([order(fit=(1, 1, 0))], [(0, 2, [0], "FIFO"), (H, 0, [1], "FIFO")],
                           refs=[0]*2, fleet=fleet)
    decisions.verify(payload, "B0", result)


def test_mixed_availability_does_not_skip_head_or_block_other_stops():
    # 队首只能用占用中的大车。站内第二票不能跳过队首，另一站仍能用小车。
    fleet = [dict(TRUCK, payload_g=100), dict(TRUCK, mm=[4000, 2000, 1600], payload_g=200)]
    payload, result = case([order("a", fit=(0, 1), mass=200), order("b", fit=(0, 1), mass=200),
                            order("b", fit=(1, 1)), order("c", fit=(1, 1))], [
        (0, 1, [0], "FIFO"), (0, 0, [3], "FIFO"),
        (H, 1, [1], "FIFO"), (2*H, 0, [2], "FIFO")], fleet=fleet)
    assert decisions.verify(payload, "B0", result)["no_vehicle"] == 1


@pytest.mark.parametrize("bill,vehicle", [
    (order(mass=800), TRUCK),
    (order(), dict(TRUCK, limit_mm3=300_000_000)),
    (order(mm=(2700, 1600, 600)), dict(TRUCK, mm=[3000, 1800, 1600])),
])
def test_full_any_exact_threshold_before_urgent(bill, vehicle):
    payload, result = case([bill], [(42*H, 0, [0], "FULL")], fleet=[vehicle], ready=[42*H])
    assert decisions.verify(payload, "B2", result)["reasons"] == {"FULL": 1}
    result["trips"][0]["why"] = "URGENT"
    with pytest.raises(ValueError):
        decisions.verify(payload, "B2", result)


@pytest.mark.parametrize("arm,bill,vehicle,when,why", [
    ("B2", order(mass=799), TRUCK, 43*H, "URGENT"),
    ("B3", order(net=400_000), TRUCK, H, "TARGET"),
    ("B3", order(net=399_999), TRUCK, 43*H, "URGENT"),
    ("B3", order(net=60_001), dict(TRUCK, source="SLOT", slot_cost_fen=60_000), H, "BUY"),
    ("B3", order(net=60_000), dict(TRUCK, source="SLOT", slot_cost_fen=60_000), 43*H, "URGENT"),
])
def test_trigger_boundaries(arm, bill, vehicle, when, why):
    payload, result = case([bill], [(when, 0, [0], why)], fleet=[vehicle], scans=[1], ready=[1])
    report = decisions.verify(payload, arm, result)
    assert report["held"] == when//H - 1
    assert report["reasons"] == {why: 1}


def test_only_prefix_controls_net_and_urgency_and_held_releases_token(monkeypatch):
    # 2 号票有足额收入且更早扫描，但装不下。1 号票的扫描时刻决定紧急触发。
    payload, result = case([order(), order(), order(net=400_000), order("b", net=400_000)], [
        (2*H, 0, [3], "TARGET"), (43*H, 0, [0, 1], "URGENT"), (44*H, 0, [2], "TARGET")],
        fleet=[dict(TRUCK, payload_g=200)], scans=[H+1, H, 0, 0], ready=[2*H]*4)
    calls = []
    plan = decisions.loading.plan

    def counted(waiting, truck):
        calls.append(1)
        return plan(waiting, truck)

    monkeypatch.setattr(decisions.loading, "plan", counted)
    report = decisions.verify(payload, "B3", result)
    assert len(calls) == 3 and report["held"] == 41
    assert report["reasons"] == {"TARGET": 2, "URGENT": 1}


def test_queue_addition_restores_balance_and_recomputes_longest_prefix():
    payload, result = case([order(mass=25, net=150_000), order(mass=8, net=100_000)],
                           [(H, 0, [0, 1, 2], "TARGET")], refs=[0, 1, 0], ready=[0, 0, 1])
    assert decisions.verify(payload, "B3", result)["held"] == 1
    result["trips"][0]["ids"].pop()
    with pytest.raises(ValueError):
        decisions.verify(payload, "B3", result)


def test_earlier_index_inserted_into_previously_blocked_prefix():
    payload, result = case([order(net=400_000), order()], [
        (H, 0, [0], "TARGET"), (42*H, 0, [1], "URGENT"), (43*H, 0, [2], "URGENT")],
        fleet=[dict(TRUCK, payload_g=100)], refs=[0, 1, 1], ready=[1, 0, 0])
    assert decisions.verify(payload, "B3", result)["calls"] == 3


def test_suffix_arrivals_do_not_rescan_already_blocked_queue(monkeypatch):
    count = 8
    payload, result = case([order()], [((42+i)*H, 0, [i], "URGENT") for i in range(count)],
                           fleet=[dict(TRUCK, payload_g=100)], refs=[0]*count,
                           ready=[0, 0, *[i*H for i in range(2, count)]])
    seen = []
    plan = decisions.loading.plan

    def counted(waiting, truck):
        seen.append(1)
        return plan(waiting, truck)

    monkeypatch.setattr(decisions.loading, "plan", counted)
    assert decisions.verify(payload, "B3", result)["calls"] == count
    assert len(seen) == count


def test_omission_ghost_assignment_and_never_ready_are_rejected():
    payload, result = case([order()], [])
    with pytest.raises(ValueError, match="应叫车"):
        decisions.verify(payload, "B0", result)
    result["tickets"][0][6] = -1
    with pytest.raises(ValueError):
        decisions.verify(payload, "B0", result)
    payload["templates"][0]["fit"] = [0]
    assert decisions.verify(payload, "B0", result)["station_checks"] == 0
    result["trips"].append({})
    with pytest.raises(ValueError):
        decisions.verify(payload, "B0", result)


@pytest.mark.parametrize("change", [
    lambda r: r["trips"][0].update(call=H),
    lambda r: r["trips"][0].update(token=False),
    lambda r: r["trips"][0].update(ids=[1, 0]),
    lambda r: r["trips"][0].update(ids=[0, 0]),
    lambda r: r["trips"][0].update(why="FULL"),
    lambda r: r["tickets"][0].__setitem__(7, -1),
    lambda r: r["tickets"][1].__setitem__(8, -1),
    lambda r: r["tickets"].pop(),
])
def test_trip_mismatch_is_rejected(change):
    payload, result = case([order()], [(0, 0, [0, 1], "FIFO")], refs=[0, 0])
    change(result)
    with pytest.raises(ValueError):
        decisions.verify(payload, "B0", result)
