"""Synthetic dispatch and record tampering checks for the calibration audit."""

import json
from copy import deepcopy

import pytest

from experiments.linyi_calibration.trips import audit
from experiments.linyi_continuous.loading import plan


def _template(stop="synthetic destination", net=75, gross=90, width=800):
    return dict(id="reused template", stop=stop, pieces=1, kind="AUTO",
                netFreightFen=net, freightFen=gross, units=[
                    dict(id="packing template", mm=[500, width, 600], grossG=100, liftMm=100,
                         carrier="PALLET", first=1, last=1, pieces=1,
                         times=dict(POSITION=8, PRESENT=23, LOAD=41)),
                ])


def _case(templates, stream, calls, handoffs, *, age=10, quantity=1, turn=1, full=True, nonbulk=()):
    rules = dict(decision=20, age=age, target=100, deadline=180, window=20, delay=5, gate=5, dock=10)
    truck = dict(mm=[3000, 2000, 1600], door_mm=[1800, 1500], payload_g=200,
                 limit_mm3=8_000_000_000, response_s=3, turn_s=turn, quantity=quantity, cost_fen=50)
    jobs = [dict(op=op, seconds=seconds, roles=[]) for op, seconds in
            [("UNLOAD", 1), ("SCAN", 8), ("PUTAWAY", 1), ("HANDOFF", 2)]]
    arm = dict(full=full, plans=[dict(bulk=full and i not in nonbulk, jobs=jobs)
                                for i in range(len(templates))])
    data = dict(horizon=500, rules=rules, truck=truck, stream=stream, templates=templates,
                scenarios=[arm])
    clock = {0, data["horizon"]}
    trips, assignments = [], {}
    for j, (call, token, ids) in enumerate(calls):
        load = plan([dict(templates[stream[i][1]], id=str(i)) for i in ids], truck)
        arrival = call + 3
        gate = arrival + 1
        dock = gate + 7
        exit_s = dock + 10 + load["load_s"]
        trip = dict(ids=ids, token=token, call=call, arrival=arrival, gate=gate, dock=dock, exit=exit_s,
                    load=load["load_s"], mass=load["mass_g"], cube=load["volume_mm3"],
                    area=load["area_mm2"], cycles=load["cycles"])
        trips.append(trip)
        clock.update((call, arrival, gate, gate + 5, dock, exit_s))
        assignments.update((i, (j, trip)) for i in ids)
    rows = []
    for i, (arrival, _) in enumerate(stream):
        ready = arrival + 10
        clock.update((arrival, arrival + 1, arrival + 9, ready))
        if i in assignments:
            j, trip = assignments[i]
            row = [ready, trip["call"], trip["exit"], j, -1, arrival, arrival + 1, arrival + 9, -1]
        else:
            handoff = handoffs[i]
            slot = ((handoff + 2) // 20 + 1) * 20
            row = [ready, handoff, slot + 5, -1, slot, arrival, arrival + 1, arrival + 9, handoff]
            clock.update((handoff, handoff + 2, slot, slot + 5))
        rows.append(row)
    last = max(row[2] for row in rows)
    if full:
        clock.update(range(20, last + 1, 20))
    on_time = sum(row[2] - (row[6] + 8) <= rules["deadline"] for row in rows)
    return data, arm, dict(events=rows, trips=trips, last=last, own=len(assignments),
                           external=len(handoffs), delivered=len(handoffs), onTime=on_time), sorted(clock)


def _duplicate_case():
    return _case([_template()], [[0, 0], [5, 0]], [(20, 0, [0, 1])], {})


def test_rebuilds_whole_order_and_retains_private_details():
    inputs = _duplicate_case()
    frozen = deepcopy(inputs)
    public, private = audit(*inputs)
    assert inputs == frozen
    assert public["self_trips"] == 1 and public["self_tickets"] == 2
    assert public["net_margin_fen"] == dict(count=1, sum=100, min=100, max=100, below_target=0)
    assert public["gross_margin_fen"]["sum"] == 130
    assert public["load_utilization"]["payload_bp"]["sum"] == 10000
    assert public["load_utilization"]["volume_bp"]["sum"] == 600
    assert public["load_utilization"]["floor_bp"]["sum"] == 1333
    assert public["timeliness"]["on_time"] == 0 and public["timeliness"]["late"] == 2
    assert "template" not in json.dumps(public) and "placements" not in public
    trip, = private["trips"]
    assert trip["load"] == 156 and trip["exit"] == 197 and trip["token_free_s"] == 198
    assert private["net_below_target"] == private["gross_below_target"] == 0
    placements = trip["load_plan"]["placements"]
    assert [(p["order_id"], p["unit_id"], p["template_id"], p["first"], p["last"]) for p in placements] == [
        ("0", "0:1", "packing template", 1, 1), ("1", "1:1", "packing template", 1, 1)]
    assert trip["load_plan"]["projection"]["centered"]


def test_checks_each_point_once_accepts_longest_prefix_and_picks_smallest_token():
    templates = [_template("z", 150), _template("a", 150)]
    stream = [[0, 0], [0, 1], [0, 0], [0, 0]]
    calls = [(20, 0, [0, 2]), (20, 1, [1]), (40, 2, [3])]
    _, private = audit(*_case(templates, stream, calls, {}, age=30, quantity=3))
    assert [t["ids"] for t in private["trips"]] == [[0, 2], [1], [3]]
    for wrong in [
        [(20, 0, [1]), (20, 1, [0, 2]), (40, 2, [3])],
        [(20, 0, [0]), (20, 1, [1]), (40, 2, [2, 3])],
        [(20, 0, [0, 2]), (20, 1, [1]), (20, 2, [3])],
        [(20, 1, [0, 2]), (20, 0, [1]), (40, 2, [3])],
    ]:
        with pytest.raises(ValueError):
            audit(*_case(templates, stream, wrong, {}, age=30, quantity=3))


def test_token_reuse_exactly_at_exit_plus_turn_before_aged_fallback():
    args = ([_template(net=150)], [[0, 0], [90, 0]])
    inputs = _case(*args, [(20, 0, [0]), (120, 0, [1])], {}, age=20)
    public, private = audit(*inputs)
    assert private["trips"][0]["token_free_s"] == 120
    assert public["refused_decisions"]["no_token"] == 1
    with pytest.raises(ValueError, match="expected self-operated trip"):
        audit(*_case(*args, [(20, 0, [0])], {1: 120}, age=20))
    with pytest.raises(ValueError, match="bulk handoff"):
        audit(*_case(*args, [(20, 0, [0]), (120, 0, [1])], {}, age=20, turn=2))


def test_counts_rejected_point_decisions_and_validate_earliest_bulk_handoff():
    templates = [_template("fee"), _template("width", width=1701),
                 _template("first", net=150), _template("second", net=150)]
    args = (templates, [[0, 0], [0, 1], [20, 2], [20, 3]], [(40, 0, [2])])
    public, _ = audit(*_case(*args, {0: 44, 1: 40, 3: 60}, age=30))
    assert public["refused_decisions"] == dict(no_token=2, geometry=2, below_target=2)
    with pytest.raises(ValueError, match="bulk handoff"):
        audit(*_case(*args, {0: 39, 1: 40, 3: 60}, age=30))


def test_cannot_call_incomplete_ticket_even_when_it_arrived_earlier():
    args = ([_template(net=150)], [[0, 0], [5, 0]])
    data, arm, result, clock = _case(*args, [(20, 0, [1]), (40, 1, [0])], {}, quantity=2)
    # The first ticket completes preparation after the first decision.
    result["events"][0][0] = 21
    result["events"][0][-2] = 20
    clock.append(21)
    audit(data, arm, result, sorted(clock))

    data, arm, result, clock = _case(*args, [(20, 0, [0, 1])], {})
    # All other source timings stay valid, but the trip calls the first ticket too soon.
    result["events"][0][0] = 21
    result["events"][0][-2] = 20
    clock.append(21)
    with pytest.raises(ValueError, match="chronology"):
        audit(data, arm, result, sorted(clock))


@pytest.mark.parametrize("field", ["call", "arrival", "gate", "dock", "exit", "load",
                                  "mass", "cube", "area", "cycles", "token"])
def test_rejects_tampered_reported_trip_values(field):
    data, arm, result, clock = _duplicate_case()
    result["trips"][0][field] += 1
    with pytest.raises(ValueError):
        audit(data, arm, result, clock)


def test_rejects_missing_event_time_integer_coercion_or_changed_piece_range():
    data, arm, result, clock = _duplicate_case()
    clock.remove(result["trips"][0]["gate"] + data["rules"]["gate"])
    with pytest.raises(ValueError, match="self-operated trip missing from clock"):
        audit(data, arm, result, clock)
    data, arm, result, clock = _duplicate_case()
    result["events"][0][0] = 10.0
    with pytest.raises(ValueError, match="integers"):
        audit(data, arm, result, clock)
    data, arm, result, clock = _duplicate_case()
    data["templates"][0]["netFreightFen"] = 75.0
    with pytest.raises(ValueError, match="net freight"):
        audit(data, arm, result, clock)
    data, arm, result, clock = _duplicate_case()
    data["templates"][0]["units"][0]["last"] = 2
    with pytest.raises(ValueError, match="件序不连续"):
        audit(data, arm, result, clock)


def test_rejects_reported_arm_and_ticket_to_trip_mismatch():
    data, arm, result, clock = _duplicate_case()
    result["onTime"] = 1
    with pytest.raises(ValueError, match="arm summary"):
        audit(data, arm, result, clock)
    data, arm, result, clock = _duplicate_case()
    result["events"][0][3] = 1
    with pytest.raises(ValueError, match="ticket disagrees"):
        audit(data, arm, result, clock)


def test_all_purchase_uses_booking_wave_without_self_dispatch():
    inputs = _case([_template()], [[0, 0]], [], {0: 18}, full=False)
    public, private = audit(*inputs)
    assert public["self_trips"] == 0 and public["net_margin_fen"]["min"] is None
    assert private["trips"] == []
    # Handoff completion is exactly on a wave boundary, so the reservation is for the next wave.
    inputs[2]["events"][0][4] = 20
    with pytest.raises(ValueError, match="purchase handoff"):
        audit(*inputs)


@pytest.mark.parametrize("full,nonbulk,quantity", [(False, (), 1), (True, (0,), 1), (True, (), 0)])
def test_rejects_self_dispatch_without_permission_or_token(full, nonbulk, quantity):
    with pytest.raises(ValueError):
        audit(*_case([_template()], [[0, 0], [0, 0]], [(20, 0, [0, 1])], {},
                     full=full, nonbulk=nonbulk, quantity=quantity))
