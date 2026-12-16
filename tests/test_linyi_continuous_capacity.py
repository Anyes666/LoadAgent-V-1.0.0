"""以合成票和车次核对连续仿真的独立仓内容量检查。"""

from copy import deepcopy

import pytest

from experiments.linyi_continuous.capacity import audit


def _template(zone, send, kind, blocks):
    return dict(zone=zone, send=send, kind=kind, blocks=blocks, scanOffset=4,
                raw=[6, 4, 1], floor=[6, 3, 2], stock={"PALLET": 1} if send else {})


def _trip(call, ids, load=8):
    arrive = gate = call + 2
    dock = gate + 45
    return dict(call=call, arrive=arrive, gate=gate, dock=dock, load=load, end=dock + 415 + load, ids=ids)


def _case():
    receive = [10, ["UNLOAD", "SCAN", "SCAN"]]
    transfer = [4, ["MOVE"]]
    send = [4, ["LINE"]]
    pack = [10, ["MAG"]]
    payload = dict(
        stream=[[0, 0], [10, 1], [38, 2]],
        templates=[_template("IN", True, "AUTO", [receive, [], send, pack]),
                   _template("WAIT", True, "FORM", [receive, transfer, send, pack]),
                   _template("ISO", False, "HOLD", [receive, transfer, [4, ["HANDOFF"]], [0, []]])],
        pools=dict.fromkeys(("UNLOAD", "SCAN", "MOVE", "LINE", "MAG", "HANDOFF", "PARK", "GATE", "DOCK",
                             "YARD", "INSPECTOR", "FORK", "SHUTTLE", "AGV", "DOLLY"), 1) | {"STAGE": 2},
        limits=dict(IN=[15, 8, 2], WAIT=[8, 4, 1], ISO=[8, 4, 1], FLOOR=[15, 6, 4], HAND=[6, 4, 1]),
        stock={"PALLET": 2, "BOX": 3},
    )
    trip = _trip(48, [0, 1])
    result = dict(tickets=[[0, 4, -1, 10, 14, 14, 38, 0, trip["end"]],
                           [10, 14, 22, 26, 38, 0, 48, 0, trip["end"]],
                           [38, 42, 48, 52, -1, 0, -1, -1, 56]], trips=[trip])
    return payload, result


def test_simultaneous_release_and_claim_and_public_aggregates():
    payload, result = _case()
    snapshot = deepcopy((payload, result))
    output = audit(payload, result)
    assert (payload, result) == snapshot
    assert output["peaks"]["zones"] == dict(IN=[12, 8, 2], WAIT=[6, 4, 1], ISO=[6, 4, 1], FLOOR=[12, 6, 4])
    assert output["peaks"]["hand"] == [6, 4, 1]
    assert output["peaks"]["stock"] == {"PALLET": 2, "BOX": 0}
    assert output["utilization_seconds"]["zones"] == dict(IN=[264, 176, 44], WAIT=[48, 32, 8],
                                                          ISO=[48, 32, 8], FLOOR=[6000, 3000, 2000])
    assert output["utilization_seconds"]["pools"] == dict(
        UNLOAD=30, SCAN=30, MOVE=8, LINE=8, MAG=34, HANDOFF=4, STAGE=50,
        PARK=45, GATE=45, DOCK=423, YARD=423, INSPECTOR=423, FORK=423, SHUTTLE=423, AGV=423, DOLLY=0,
    )
    assert output["peaks"]["pools"] == (dict.fromkeys(payload["pools"], 1) | {"STAGE": 2, "DOLLY": 0})
    assert output["checks"] == dict(tickets=3, trips=1, trip_tickets=2, stages=10,
                                    hand_windows=1, stock_item_windows=1, zone_intervals=7,
                                    pool_intervals=23, zone_checkpoints=13, pool_checkpoints=43)


@pytest.mark.parametrize(("category", "name", "value"), [
    ("limits", "IN", [14, 8, 2]),
    ("limits", "WAIT", [8, 3, 1]),
    ("limits", "ISO", [8, 4, 0]),
    ("limits", "FLOOR", [14, 6, 4]),
    ("limits", "HAND", [5, 4, 1]),
    ("stock", "PALLET", 1),
    ("pools", "STAGE", 1),
    *(("pools", resource, 0) for resource in ("SCAN", "MAG", "PARK", "GATE", "DOCK", "YARD", "INSPECTOR",
                                             "FORK", "SHUTTLE", "AGV")),
])
def test_capacity_rejects_overflow(category, name, value):
    payload, result = _case()
    payload[category][name] = value
    with pytest.raises(ValueError, match=rf"{name}.*容量超限"):
        audit(payload, result)


@pytest.mark.parametrize(("zone", "quantity"), [("IN", "raw"), ("FLOOR", "floor")])
def test_space_demand_scaled_at_exact_integer_limit(zone, quantity):
    payload, result = _case()
    payload["templates"][0][quantity][0] = 4
    payload["limits"][zone][0] = 12
    assert audit(payload, result)["peaks"]["zones"][zone][0] == 10
    payload["limits"][zone][0] -= 1
    with pytest.raises(ValueError, match=rf"{zone}.*容量超限"):
        audit(payload, result)


@pytest.mark.parametrize(("index", "field", "value", "reason"), [
    (0, 0, -1, "卸扫审"),
    (0, 1, 5, "卸扫审"),
    (0, 2, 10, "应为空"),
    (1, 2, 19, "早于上一段结束"),
    (1, 3, 25, "早于上一段结束"),
    (1, 4, 29, "早于上一段结束"),
    (0, 5, -1, "MAG"),
    (0, 6, 37, "发运时序"),
    (0, 7, 1, "关联或时序"),
    (0, 8, 519, "关联或时序"),
    (2, 8, 55, "外移时序"),
])
def test_ticket_timeline_checks(index, field, value, reason):
    payload, result = _case()
    result["tickets"][index][field] = value
    with pytest.raises(ValueError, match=reason):
        audit(payload, result)


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("arrive", 47, "车次时序"),
    ("gate", 51, "车次时序"),
    ("end", 517, "车次时序"),
    ("call", 47, "关联或时序"),
    ("ids", [0, 0], "缺失、重复或无效"),
    ("ids", [0, 2], "缺失、重复或无效"),
    ("ids", [0], "缺少关联车次"),
])
def test_trip_timeline_and_cross_reference(field, value, reason):
    payload, result = _case()
    result["trips"][0][field] = value
    with pytest.raises(ValueError, match=reason):
        audit(payload, result)


def test_stage3_extra_seconds_hold_all_resources_and_new_uses_dolly():
    payload, result = _case()
    payload["templates"][0]["blocks"][3] = [10, ["MAG", "LINE"]]
    payload["templates"][1]["kind"] = "NEW"
    with pytest.raises(ValueError, match="LINE.*容量超限"):
        audit(payload, result)
    payload["pools"]["LINE"] = 2
    assert audit(payload, result)["utilization_seconds"]["pools"]["DOLLY"] == 423
    payload["pools"]["DOLLY"] = 0
    with pytest.raises(ValueError, match="DOLLY.*容量超限"):
        audit(payload, result)


def test_one_equipment_slot_per_vehicle_when_two_tickets_use_it():
    payload, result = _case()
    payload["templates"][1]["kind"] = "AUTO"
    assert audit(payload, result)["utilization_seconds"]["pools"]["AGV"] == 423


def test_vehicle_cycles_share_a_dock_only_at_the_handoff_second():
    payload, result = _case()
    trip = result["trips"][0]
    trip["ids"] = [0]
    other = _trip(trip["end"] - 47, [1])
    result["trips"].append(other)
    result["tickets"][1][7:] = [1, other["end"]]
    output = audit(payload, result)
    assert output["peaks"]["pools"]["DOCK"] == 1
    assert output["utilization_seconds"]["pools"]["DOCK"] == 846
    other = _trip(other["call"] - 1, [1])
    result["trips"][1] = other
    result["tickets"][1][8] = other["end"]
    with pytest.raises(ValueError, match="DOCK.*容量超限"):
        audit(payload, result)


@pytest.mark.parametrize("send", [False, True])
def test_fixed_windows_reset_on_handoff_start_not_end(send):
    payload, _ = _case()
    boundary = 28_800 if send else 14_400
    blocks = [[2, ["UNLOAD"]], None, [2, ["LINE"]], [1, ["MAG"]] if send else []]
    row = _template("IN", send, "AUTO" if send else "HOLD", blocks)
    row["scanOffset"] = 1
    payload.update(stream=[[boundary - 12, 0], [boundary - 10, 0]], templates=[row])
    payload["pools"].update(LINE=2, MAG=2)
    payload["stock"]["PALLET"] = 1
    trips = [_trip(boundary + 3, [0, 1])] if send else []

    def ticket(arrival, handoff):
        if send:
            return [arrival, arrival + 1, -1, handoff, handoff + 2, 0, handoff + 3, 0, trips[0]["end"]]
        return [arrival, arrival + 1, -1, handoff, -1, 0, -1, -1, handoff + 2]

    first_ticket = ticket(boundary - 12, boundary - 1)
    result = dict(tickets=[first_ticket, ticket(boundary - 10, boundary)], trips=trips)
    checks = audit(payload, result)["checks"]
    assert checks["stock_item_windows" if send else "hand_windows"] == 2
    result["tickets"][1] = ticket(boundary - 10, boundary - 1)
    with pytest.raises(ValueError, match=r"stock\.PALLET" if send else "HAND"):
        audit(payload, result)


def test_empty_run_returns_zero_occupancy():
    payload, _ = _case()
    payload["stream"] = []
    output = audit(payload, dict(tickets=[], trips=[]))
    assert not any(output["peaks"]["pools"].values())
    assert not any(output["checks"].values())
