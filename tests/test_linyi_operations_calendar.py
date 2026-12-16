"""Synthetic ticket and vehicle ledgers only. No scheduler or business input."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from experiments.linyi_operations import calendar_audit as audit


ROOT = Path(__file__).resolve().parents[1] / "experiments"
FLEET = json.loads((ROOT / "linyi_operations/design.json").read_text(encoding="utf-8"))["fleet"]
PARAMS = json.loads((ROOT / "linyi_warehouse/scenario.json").read_text(encoding="utf-8"))["params"]


def _ticket(key, n=1, carrier="PALLET", stop="P"):
    auto = carrier == "PALLET"
    times = dict(POSITION=8, PRESENT=12) if auto else dict(POSITION=8, FORM_PRESENT=40, FORM_LOAD=80)
    units = [dict(id=f"{key}.{i}", carrier=carrier, grossG=500_000, times=times,
                  mm=[1200, 1000, 1000] if auto else [1400, 1200, 1000]) for i in range(1, n + 1)]
    return dict(id=key, kind="AUTO" if auto else "FORM", units=units, stop=stop)


def _sample():
    vehicles = {name: dict(mm=[length, 2450, 3000], door_mm=[2400, 2800],
                           payload_g=10_000_000, limit_mm3=42_000_000_000)
                for name, length in zip(("6.8米", "9.6米", "13.75米", "17.5米"), (6800, 9600, 13750, 17500))}
    sc = dict(id="JOIN", branch="return", closeS=14400, hetero=True, mix=True, tier=True)
    # Ticket array order deliberately differs from same-second stock withdrawals.
    rows = [_ticket("B", carrier="BAG"), _ticket("C"), _ticket("A", 2),
            dict(id="H", kind="HOLD", stop="P", units=[])]
    payload = dict(design=dict(fleet=deepcopy(FLEET)), vehicles=vehicles, tickets=deepcopy(rows),
                   params=deepcopy(PARAMS), variants={"return": rows})
    stock = [[100, "PALLET", -2, 38, "A"], [100, "BAG", -1, 15, "B"], [100, "PALLET", -1, 37, "C"]]
    ops = []

    def op(step, seconds, resources, start=None):
        t = start if start is not None else ops[-1][4]
        ops.append(["T0001", step, t, t, t + seconds, [r + ".1" for r in resources.split()]])

    op("BOOK", 300, "", 14400)
    op("INBOUND", 1800, "")
    op("CHECKIN", 45, "GATE PARK")
    op("BACK", 45, "DOCK YARD PARK", 17000)
    op("PREPARE", 90, "DOCK")
    for load, fixture in ((71, ""), (87, "BEAM"), (69, "PARTITION"), (60, "PARTITION")):
        if fixture:
            op(fixture, 120 if fixture == "BEAM" else 75, "DOCK FORK INSPECTOR")
        op("POSITION", 8, "DOCK FORK")
        if load == 69:
            op("FORM_PRESENT", 40, "DOCK FORK SHUTTLE")
            op("FORM_LOAD", 69, "DOCK FORK")
        else:
            op("PRESENT", 12, "DOCK FORK GANTRY")
            op("LOAD", load, "DOCK FORK")
    op("SECURE", 240, "DOCK INSPECTOR")
    op("EXIT", 40, "DOCK YARD GATE")
    end = ops[-1][4]
    trip = dict(id="T0001", stop="P", carrier="PALLET", orders=["A", "B", "C"],
                units=["A.1", "A.2", "B.1", "C.1"], vehicle="6.8米", slot=6, close=14400,
                call=14400, arrive=16500, check=16545, ready=17000, back=17000, exit=end,
                bay="DOCK.1", grossG=2_130_000, outerMm3=5_624_000_000, lengthMm=3800,
                dividers=[3, 4], decks=[2], placements=[["A.1", 5450, 725, 0], ["A.2", 5450, 725, 1350],
                                                       ["B.1", 3900, 625, 0], ["C.1", 2550, 725, 0]])
    orders = [dict(id=k, kind="FORM" if k == "B" else "AUTO", reserved=100,
                   ready=17000 if k == "B" else 500, exit=end, trip="T0001") for k in "ABC"]
    orders.append(dict(id="H", kind="HOLD", reserved=None, ready=None, exit=None, trip=None))
    result = dict(id="JOIN", release=False, orders=orders, ops=ops, stock=stock, trips=[trip], last=end)
    return payload, sc, result


def test_join_calendar_and_vehicle_ledger():
    sample = _sample()
    before = deepcopy(sample)
    assert audit.verify(*sample) == dict(status="PASS", trips=1, shipped=3, units=4, skipped_slots=0,
                                         expired_slots=6, dividers=2, decks=1, by_vehicle={"6.8米": 1})
    assert sample == before


def test_calendar_latest_only_and_period_boundaries():
    payload, sc, _ = _sample()
    sc.update(id="FLEET", tier=False, mix=False, closeS=7200)
    # A leaves one space. B cannot join. C must not return to A's space.
    allocation = [(0, _ticket("A", 6)), (1, _ticket("B", 7)), (2, _ticket("C")),
                  (2, _ticket("D", stop="Q")), (7199, _ticket("E")), (7200, _ticket("F"))]
    groups, skipped, expired = audit._calendar(payload, sc, allocation)
    assert [(t.slot, t.close, t.orders) for t in groups] == [
        (1, 7200, ["A"]), (3, 7200, ["B"]), (4, 7200, ["C", "E"]),
        (5, 7200, ["D"]), (6, 14400, ["F"])]
    assert (skipped, expired) == (2, 0)
    sc["hetero"] = False
    groups, skipped, expired = audit._calendar(payload, sc, [(0, _ticket(k, stop=k)) for k in "ABCDEFG"])
    assert [(t.close, t.slot, t.vehicle) for t in groups] == [(7200, i, "9.6米") for i in range(7)]
    assert (skipped, expired) == (0, 0)


def test_unfit_ticket_rejected_after_one_cycle():
    payload, sc, result = _sample()
    for vehicle in payload["vehicles"].values():
        vehicle["door_mm"][1] = 1104
    with pytest.raises(ValueError, match="首票"):
        audit.verify(payload, sc, result)


def test_all_held_no_trip():
    payload, sc, result = _sample()
    payload["variants"]["return"] = payload["variants"]["return"][-1:]
    payload["tickets"] = payload["tickets"][-1:]
    result.update(stock=[], orders=result["orders"][-1:], ops=[], trips=[])
    assert audit.verify(payload, sc, result)["trips"] == 0


def test_stop_cannot_change_together_with_manifest():
    payload, sc, result = _sample()
    for ticket in payload["variants"]["return"]:
        ticket["stop"] = "Q"
    result["trips"][0]["stop"] = "Q"
    with pytest.raises(ValueError, match="交接点"):
        audit.verify(payload, sc, result)


def test_reference_curve_and_rounding():
    assert [audit._pallet_seconds(x) for x in range(1350, 8851, 1250)] == [52, 58, 62, 68, 72, 76, 82]
    assert [audit._pallet_seconds(x) for x in (1224, 1225, 1975, 6050, 8974, 8975, 16750)] == [
        51, 52, 55, 71, 82, 83, 114]


@pytest.mark.parametrize("field,bad", [
    ("slot", 7), ("vehicle", "9.6米"), ("close", 7200), ("call", 21600), ("id", "T0002"),
    ("stop", "Q"), ("carrier", "BAG"), ("orders", ["B", "A", "C"]), ("units", ["A.1", "A.2"]),
    ("decks", []), ("dividers", [3]), ("grossG", 2_000_000), ("outerMm3", 5_623_999_999),
    ("lengthMm", 5000), ("ready", 16999), ("check", 16500), ("back", 16545), ("bay", "DOCK.2")
])
def test_reject_manifest_mutations(field, bad):
    payload, sc, result = _sample()
    result["trips"][0][field] = bad
    with pytest.raises(ValueError):
        audit.verify(payload, sc, result)


@pytest.mark.parametrize("step,field,bad", [
    ("BOOK", 2, 14399), ("CHECKIN", 5, ["GATE.1"]), ("BACK", 2, 16545),
    ("BEAM", 1, "PARTITION"), ("BEAM", 5, ["DOCK.1", "FORK.1"]),
    ("PRESENT", 5, ["DOCK.1", "FORK.2", "GANTRY.1"]), ("PARTITION", 4, 0),
    ("FORM_LOAD", 4, 0), ("FORM_PRESENT", 5, ["DOCK.1", "FORK.1", "GANTRY.1"]),
    ("SECURE", 5, ["DOCK.1", "INSPECTOR.2"]), ("EXIT", 0, "unknown")
])
def test_reject_operation_mutations(step, field, bad):
    payload, sc, result = _sample()
    op = next(row for row in result["ops"] if row[1] == step)
    op[field] = op[4] - 1 if field == 4 else bad
    with pytest.raises(ValueError):
        audit.verify(payload, sc, result)


@pytest.mark.parametrize("change", [
    lambda r: r["trips"][0]["placements"][1].__setitem__(3, 0),
    lambda r: r["orders"][0].update(trip="T0002"),
    lambda r: r["orders"][-1].update(exit=0),
    lambda r: r["stock"].reverse(),
    lambda r: r["stock"].pop(),
    lambda r: r["stock"].append(r["stock"][0]),
    lambda r: r["ops"].pop(),
    lambda r: r["ops"].append(["A.1", "BOOK", 1, 1, 301, []]),
    lambda r: r.update(last=100),
])
def test_reject_inconsistent_ledgers(change):
    payload, sc, result = _sample()
    change(result)
    with pytest.raises(ValueError):
        audit.verify(payload, sc, result)
