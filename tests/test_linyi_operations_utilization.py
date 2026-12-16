"""用构造事件校验匿名作业账本，零企业输入。"""

import json
from pathlib import Path

import pytest

from experiments.linyi_operations import utilization
from test_linyi_operations_hub import java, scenario as hub_scenario
from test_linyi_warehouse_hub import java as base_java, scenario as base_scenario


CUT = 72 * 3600


def _payload(tickets, **pools):
    path = Path(utilization.__file__).with_name("design.json")
    design = json.loads(path.read_text(encoding="utf-8"))
    return dict(tickets=tickets, variants={"return": tickets}, params=dict(pools=dict(REVIEW=3, **pools)),
                design={field: design[field] for field in ("flow", "fleet", "version")})


@pytest.fixture
def snapshot():
    a, d, h = "PRIVATE-REENTRY", "PRIVATE-SHIP", "PRIVATE-HOLD"
    ua, ud = "PRIVATE-UNIT-A", "PRIVATE-UNIT-D"
    ta, td = "PRIVATE-TRIP-A", "PRIVATE-TRIP-D"
    payload = _payload([dict(id=a, units=[dict(id=ua)]), dict(id=d, units=[dict(id=ud)]), dict(id=h, units=[])],
                       STAGE=2, AGV=1, TECH=1, DOCK=1, INSPECTOR=1)
    orders = [dict(id=a, kind="FORM", hold=15, zoneOut=CUT - 10, exit=CUT + 30, queueAt=CUT - 30,
                   reserved=CUT - 12),
              dict(id=d, kind="FORM", exit=CUT, queueAt=44, reserved=50),
              dict(id=h, kind="HOLD", hold=40, handed=CUT + 70, zoneOut=CUT + 70, exit=None)]
    trips = [dict(id=ta, exit=CUT + 30, orders=[a], units=[ua]), dict(id=td, exit=CUT, orders=[d], units=[ud])]
    ops = [
        (a, "UNLOAD", 0, 1, 11, ["RECV.1", "PORTER.1", "MOVER.1"]),
        (d, "UNLOAD", 0, 3, 13, ["RECV.2", "PORTER.2", "MOVER.2"]),
        (h, "UNLOAD", 0, 13, 23, ["RECV.2", "PORTER.2", "MOVER.2"]),
        (a, "PUT", 11, 11, 15, ["PORTER.1", "MOVER.1"]),
        (h, "PUT", 25, 30, 40, ["ISOTECH.1", "ISOMOVER.1"]),
        (h, "EXAM", 40, 40, 49, ["ISOTECH.1"]),
        (ud, "FORM_FIX", 60, 60, 65, ["TECH.1"]),
        (a, "REJOIN", CUT - 12, CUT - 12, CUT - 10, ["PORTER.1", "MOVER.1"]),
        (ua, "FORM_FIX", CUT - 8, CUT - 8, CUT + 2, ["TECH.1"]),
        (td, "SECURE", CUT - 5, CUT - 5, CUT - 2, ["DOCK.1", "INSPECTOR.1"]),
        (h, "HANDOFF", CUT - 2, CUT + 10, CUT + 70, ["RETURNBAY.1", "ISOTECH.1", "ISOMOVER.1"]),
        (ta, "SECURE", CUT + 20, CUT + 20, CUT + 27, ["DOCK.1", "INSPECTOR.1"]),
        (ua, "RETURN", CUT + 20, CUT + 20, CUT + 80, ["AGV.1"]),
    ]
    locks = [(owner, asset, start, end) for owner, _, _, start, end, assets in ops
             for asset in assets if not asset.startswith("DOCK.")]
    locks.extend([(ud, "STAGE.1", 50, CUT - 8), (ua, "STAGE.2", CUT - 12, CUT + 7),
                  (td, "DOCK.1", CUT - 25, CUT), (ta, "DOCK.1", CUT + 7, CUT + 30)])
    result = dict(orders=orders, trips=trips, ops=ops[::-1], locks=locks[::-1],
                  stock=[[CUT + 900, "PALLET", 1, 3, "SUPPLY"]], last=CUT + 1000)
    return payload, dict(id="RETURN", branch="return", review=2), result


def test_windows_role_seconds_queue_and_half_open_peaks(snapshot):
    data = utilization.summarize(*snapshot)
    fixed, full = data["fixed72h"], data["fullOperations"]
    assert fixed["fromS"] == full["fromS"] == 0
    assert (fixed["toS"], full["toS"]) == (CUT, CUT + 80)
    assert data["effectiveEndComponents"] == dict(lastNormalExitS=CUT + 30, lastHoldS=40,
                                                 lastHandoffS=CUT + 70, lastServiceEndS=CUT + 80)
    assert fixed["byRole"]["REVIEW"]["capacity"] == 2
    assert fixed["byRole"]["PORTER"]["capacity"] == 3
    assert fixed["byRole"]["PORTER"]["peakService"] == fixed["byRole"]["PORTER"]["peakLocked"] == 2
    assert fixed["byRole"]["PORTER"]["queueS"] == fixed["byRole"]["MOVER"]["queueS"] == 17
    assert fixed["byOperation"]["UNLOAD"] == dict(operations=3, completed=3, serviceS=30, queueS=17, personS=30)
    assert fixed["byOperation"]["HANDOFF"] == dict(operations=0, completed=0, serviceS=0, queueS=2, personS=0)
    assert full["byOperation"]["HANDOFF"] == dict(operations=1, completed=1, serviceS=60, queueS=12, personS=60)
    dock = fixed["byRole"]["DOCK"]
    assert dock["serviceS"] == 3 and dock["lockedS"] == 25 and dock["lockedIdleS"] == 22
    assert dock["capacityS"] == dock["freeS"] + dock["lockedS"] == CUT
    assert dock["serviceShare"] == 3 / CUT and dock["lockedShare"] == 25 / CUT
    stage = fixed["byRole"]["STAGE"]
    assert stage["serviceS"] == stage["peakService"] == 0
    assert stage["lockedIdleS"] == stage["lockedS"] == CUT - 50 - 8 + 12
    assert stage["queueS"] == 24 and stage["peakLocked"] == 2


def test_labor_attribution_handling_and_actual_payments(snapshot):
    data = utilization.summarize(*snapshot)
    assert data["laborIllustrationFenPerHour"] == 3600
    assert data["payments"] and all(value is None for value in data["payments"].values())
    fixed, full = data["fixed72h"], data["fullOperations"]
    for window, person in ((fixed, 71), (full, 140)):
        labor = window["labor"]
        assert labor["personS"] == labor["illustrationFen"] == person
        assert sum(row["personS"] for row in window["byRole"].values()) == person
        assert sum(row["personS"] for row in labor["byDisposition"].values()) == person
    fixed_labor = fixed["labor"]["byDisposition"]
    full_labor = full["labor"]["byDisposition"]
    assert [fixed_labor[s]["personS"] for s in ("SHIPPED", "HELD", "PENDING")] == [18, 29, 24]
    assert [full_labor[s]["personS"] for s in ("SHIPPED", "HELD", "PENDING")] == [51, 89, 0]
    shipped = full_labor["SHIPPED"]["byOwner"]
    assert [shipped[k]["personS"] for k in ("TICKET", "UNIT", "TRIP")] == [26, 15, 10]
    assert [shipped[k]["owners"] for k in ("TICKET", "UNIT", "TRIP")] == [2, 2, 2]
    assert full_labor["HELD"]["byRole"]["ISOTECH"] == 79
    assert full["handling"]["moves"]["completed"] == 7
    assert full["handling"]["byOperation"]["EXAM"]["serviceS"] == 9
    assert full["handling"]["byOperation"]["REPACK"]["operations"] == 0
    assert "PRIVATE" not in json.dumps(data, ensure_ascii=False, allow_nan=False)


def test_base_keeps_legacy_roles_and_hold_is_an_effective_endpoint():
    payload = _payload([dict(id="WIRE", units=[])], RFID=2, STAGE=14, TECH=1)
    payload.pop("design")
    result = dict(orders=[dict(id="WIRE", kind="HOLD", hold=20, exit=None)], trips=[], last=CUT,
                  ops=[("WIRE", "SCAN", 0, 0, 8, ["RFID.1"]), ("WIRE", "REVIEW", 8, 8, 18, ["REVIEW.1"])],
                  locks=[("WIRE", "RFID.1", 0, 8), ("WIRE", "REVIEW.1", 8, 18)])
    data = utilization.summarize(payload, dict(id="BASE", review=2), result)
    full = data["fullOperations"]
    assert full["toS"] == 20 and data["fixed72h"]["toS"] == CUT
    assert set(full["byRole"]) == {"RFID", "REVIEW", "STAGE", "TECH"}
    assert full["labor"]["byDisposition"]["HELD"]["byOwner"]["TICKET"]["personS"] == 10
    assert full["handling"]["moves"]["operations"] == 0


def test_handoff_event_can_end_the_full_window(snapshot):
    payload, scenario, result = snapshot
    result["ops"] = [op for op in result["ops"] if op[1] not in ("HANDOFF", "RETURN")]
    result["locks"] = [lock for lock in result["locks"] if lock[3] <= CUT + 30]
    assert utilization.summarize(payload, scenario, result)["fullOperations"]["toS"] == CUT + 70


def test_unregistered_owner_is_rejected_without_identifier(snapshot):
    payload, scenario, result = snapshot
    owner, *operation = result["ops"][0]
    result["ops"][0] = (owner + "-STRAY", *operation)
    with pytest.raises(ValueError, match="^作业主体或工序无效$"):
        utilization.summarize(payload, scenario, result)


def test_constructed_join_from_native_hub(java):
    payload = hub_scenario("JOIN")
    result = java(payload)["result"]
    scenario, = payload["scenarios"]
    output = utilization.summarize(payload, scenario, result)
    full = output["fullOperations"]
    assert full["toS"] < result["last"]
    expected = {"UNLOAD": 5, "FEEDIN": 2, "PUT": 3, "EXAM": 3, "REPACK": 1,
                "REJOIN": 1, "HANDOFF": 2, "PARTITION": 1, "BEAM": 1}
    assert {name: row["completed"] for name, row in full["handling"]["byOperation"].items()} == expected
    states = full["labor"]["byDisposition"]
    assert states["SHIPPED"]["byOwner"]["TICKET"]["owners"] == 3
    assert states["SHIPPED"]["byOwner"]["UNIT"]["owners"] == 2
    assert states["SHIPPED"]["byOwner"]["TRIP"]["owners"] == 1
    assert states["HELD"]["byOwner"]["TICKET"]["owners"] == 2
    assert states["PENDING"]["personS"] == 0


def test_constructed_base_from_legacy_hub(base_java):
    payload = base_scenario()
    scenario = next(row for row in payload["scenarios"] if row["id"] == "BASE")
    payload["scenarios"] = [scenario]
    result = base_java(payload)["BASE"]["result"]
    full = utilization.summarize(payload, scenario, result)["fullOperations"]
    assert full["toS"] < result["last"]
    assert full["byRole"]["STAGE"]["lockedIdleS"] > 0
    assert full["byRole"]["STAGE"]["serviceS"] == 0
    assert full["byOperation"]["SUPPLY"]["completed"] > 0
    assert full["handling"]["moves"]["completed"] == 0
    assert full["labor"]["byDisposition"]["HELD"]["byOwner"]["TICKET"]["owners"] == 4
