"""Synthetic centered rows only. No batch access or simulation."""
from copy import deepcopy
import json

import pytest

from experiments.linyi_warehouse import sweep


def _case(carrier="PALLET", n=3, width=1001, height=1700):
    kind, step = ("AUTO", "LOAD") if carrier == "PALLET" else ("FORM", "FORM_LOAD")
    truck = dict(mm=[9600, 2450, 3000], door_mm=[2400, 2900], maxUnits=7, endMm=150, gapMm=50)
    units = [dict(id=f"secret-unit-{i}", mm=[1200, width, height], carrier=carrier) for i in range(n)]
    ticket = dict(id="secret-ticket", kind=kind, stop="secret-stop", units=units)
    payload = dict(params=dict(truck=truck, endClearanceMm=150), tickets=[ticket])
    trip = dict(id="secret-truck", stop=ticket["stop"], carrier=carrier, orders=[ticket["id"]],
                units=[u["id"] for u in units],
                placements=[[u["id"], 8250-i*1250, (2450-width)/2, 0] for i, u in enumerate(units)])
    run = dict(trips=[trip], orders=[dict(id=ticket["id"], kind=kind, trip=trip["id"])],
               ops=[[trip["id"], step, 0, i*10, i*10+10, []] for i in reversed(range(n))])
    return payload, run


def _probe(summary, axis, extra):
    return next(row for row in summary["sensitivity"][axis] if row["extraMm"] == extra)


@pytest.mark.parametrize("carrier", ["PALLET", "BAG", "DRUM", "LONG", "PANEL", "COIL", "ODD"])
def test_ordinal_load_reverse_unload_and_private_output(carrier):
    pair = _case(carrier)
    original = deepcopy(pair)
    summary, private = sweep.audit(*pair)
    assert pair == original and sweep.audit(*pair) == (summary, private)
    assert "secret" not in json.dumps(summary, allow_nan=False)
    assert summary["status"] == "PASS" and summary["release"] is False
    assert summary["byCarrier"][carrier]["units"] == 3 and summary["pairChecksPerDirection"] == 3
    assert summary["minimumMm"]["sideEach"] == 699.5
    assert summary["minimumMm"]["liftPlusTop"] == 1200
    assert summary["minimumMm"]["frontAfterInset"] is None
    a, b, c = private["positions"]
    assert [r["unloadRank"] for r in (a, b, c)] == [3, 2, 1]
    assert a["loadGapsMm"] == a["unloadGapsMm"] == {}
    assert b["loadIntervalS"] == [10, 20] and b["marginsMm"]["prior"] == 50
    assert c["loadGapsMm"] == c["unloadGapsMm"] == {a["unit"]: 1300, b["unit"]: 50}
    assert _probe(summary, "forward", 50)["touchingUnits"] == 2
    assert _probe(summary, "forward", 51)["exceeded"] == dict(trips=1, units=2)
    assert _probe(summary, "nominalFront", 68)["minimumMm"] == 82


def test_sweep_detects_blocker_even_if_both_final_boxes_are_disjoint():
    payload, run = _case()
    a, b, c = run["trips"][0]["placements"]
    a[1], b[1], c[1] = 4000, 8250, 5750
    summary, private = sweep.audit(payload, run)
    assert summary["status"] == "FAIL"
    last = private["positions"][-1]
    assert "PATH_BLOCKED" in last["issues"]
    assert last["loadGapsMm"] == last["unloadGapsMm"] == {a[0]: -2950, b[0]: 1300}


def test_reserved_gap_failure_is_distinct_from_intersection():
    payload, run = _case(n=2)
    run["trips"][0]["placements"][1][1] += 1
    summary, private = sweep.audit(payload, run)
    assert summary["minimumMm"]["prior"] == 49
    assert summary["failed"] == dict(units=1, trips=1)
    assert private["positions"][1]["issues"] == ["ROW_SEQUENCE", "GAP_RESERVE"]


def test_one_long_unit_and_configured_front_intrusion():
    payload, run = _case("LONG", n=1, width=1250)
    payload["tickets"][0]["units"][0]["mm"][0] = 6200
    run["trips"][0]["placements"][0][1] = 3250
    truck = payload["params"]["truck"]
    truck["frontInsetMm"] = 68
    summary, _ = sweep.audit(payload, run)
    assert summary["minimumMm"]["prior"] is None and summary["pairChecksPerDirection"] == 0
    assert summary["minimumMm"]["forward"] == summary["minimumMm"]["frontAfterInset"] == 82
    truck["frontInsetMm"] = 151
    summary, private = sweep.audit(payload, run)
    assert summary["status"] == "FAIL" and private["positions"][0]["issues"] == ["FRONT_INTRUSION"]


@pytest.mark.parametrize("w,h,expected", [(2401, 2900, "FAIL"), (2400, 2901, "FAIL"), (2400, 2900, "PASS")])
def test_aperture_boundary(w, h, expected):
    summary, _ = sweep.audit(*_case(width=w, height=h))
    assert summary["status"] == expected
    assert summary["minimumMm"]["sideEach"] == (2400-w)/2
    assert summary["minimumMm"]["liftPlusTop"] == 2900-h


def test_body_limits_and_door_end_overflow():
    payload, run = _case(n=1, width=2451, height=3001)
    payload["params"]["truck"]["door_mm"] = [2500, 3100]
    payload["tickets"][0]["units"][0]["mm"][0] = 9301
    run["trips"][0]["placements"][0][1] = 149
    summary, private = sweep.audit(payload, run)
    assert private["positions"][0]["issues"] == ["END_RESERVE", "APERTURE"]
    assert summary["minimumMm"]["sideEach"] == -0.5
    assert summary["minimumMm"]["liftPlusTop"] == -1


@pytest.mark.parametrize("bad", ["floor", "center", "owner", "missing", "mixed", "stop", "order",
                                 "overlap", "repeat", "vehicle", "hold", "duration", "duplicate"])
def test_reject_unjoinable_or_out_of_scope_ledger(bad):
    payload, run = _case()
    trip = run["trips"][0]
    if bad == "floor":
        trip["placements"][0][-1] = -1
    elif bad == "center":
        trip["placements"][0][2] += 1
    elif bad == "owner":
        run["ops"][0][0] = "other"
    elif bad == "missing":
        run["ops"].pop()
    elif bad == "mixed":
        payload["tickets"][0]["units"][-1]["carrier"] = "COIL"
    elif bad == "stop":
        trip["stop"] = "other"
    elif bad == "order":
        trip["units"].reverse()
    elif bad == "overlap":
        run["ops"][0][3] -= 1
    elif bad == "repeat":
        trip["orders"] *= 2
    elif bad == "vehicle":
        payload["params"]["truck"]["mm"][0] = 6800
    elif bad == "hold":
        run["orders"][0]["kind"] = "HOLD"
    elif bad == "duration":
        run["ops"][0][4] = run["ops"][0][3]
    elif bad == "duplicate":
        payload["tickets"][0]["units"] *= 2
    with pytest.raises(ValueError):
        sweep.audit(payload, run)


def test_empty_scope_does_not_certify_motion():
    payload, run = _case()
    run["orders"][0].update(kind="HOLD", trip=None)
    run.update(trips=[], ops=[])
    summary, private = sweep.audit(payload, run)
    assert summary["status"] == "NO_LOAD" and summary["minimumMm"] == {}
    assert private == dict(positions=[])
