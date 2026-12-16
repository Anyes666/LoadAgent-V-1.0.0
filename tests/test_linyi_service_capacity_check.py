"""纯合成的秒级仓容、移交、工位和库存账。"""

import json

import pytest

from experiments.linyi_service.capacity_check import inspect_capacity


def sample():
    params = dict(stockS=28800, stock={"PALLET": 2}, stageCount=1, pools={"STAGE": 1},
                  scanS=1, reviewS=1)
    flow = dict(ratio=[6, 5], limits=dict(IN=[10, 5, 3], WAIT=[10, 5, 2], ISO=[10, 5, 1]),
                times={op: [1, 0, 0, 0] for op in "UNLOAD PUT EXAM REPACK REJOIN FEEDIN HANDOFF".split()},
                slotsHour=4, handoff=[10, 5, 2])
    warehouse = dict(floorFactor=[6, 5], floorLimits=[2, 2, 4], supplier=dict(TOTE=5, SKID=1, LOOSE=2))
    bills = []
    raw = dict(last=28800, orders=[], ops=[], locks=[], trips=[], stock=[])
    for i, (key, kind) in enumerate((("plain", "AUTO"), ("return", "NEW"),
                                     ("risk", "HOLD"), ("other", "HOLD"))):
        units = []
        if i < 2:
            for j in range(2):
                units.append(dict(id=f"{key}.{j}", carrier=("PALLET", "TOTE")[i],
                                  grossG=2000, mm=[101-i, 101-i, 200], pieces=1 if i == 0 else j + 2))
        b = dict(id=key, kind=kind, reason="HOLD" if i >= 2 else None, hard=i == 2, reentry=i == 1,
                 weightG=3000, pieces=5 if i == 1 else 2, declaredMm3=101, scans=[0], intakeN=1, units=units)
        bills.append(b)
        # 第四票在场外等到第一票 FEEDIN 完工，收货和下一分区短时同时占用。
        t = 3 if i == 3 else 0
        row = dict(id=key, kind=kind, reason=b["reason"], reentry=b["reentry"], scan=0, inAt=t,
                   inOut=t + (4 if i else 3), scanStart=t+1, screen=t+2, decision=t+(3 if i else 2),
                   hold=None, zone=None, holdArea=None, zoneAt=None, zoneOut=None, assessed=None,
                   confirm=None, handed=None, queueAt=None, reserved=None, ready=None, floorOut=None,
                   trip=None, exit=None)
        raw["orders"].append(row)

        def job(op, queue, start=None):
            start = queue if start is None else start
            raw["ops"].append([key, op, queue, start, start+1, []])

        job("UNLOAD", t)
        job("SCAN", t+1)
        if i:
            zone = "ISO" if b["hard"] else "WAIT"
            row.update(zone=zone, holdArea=zone, hold=t+4, zoneAt=t+3, assessed=t+5)
            job("REVIEW", t+2)
            job("PUT", t+3)
            job("EXAM", t+4)
        if i >= 2:
            row.update(confirm=14400, handed=14401, zoneOut=14401)
            job("HANDOFF", 14400)
        elif i:
            row.update(queueAt=6, reserved=8, ready=10, floorOut=24, trip="vehicle", exit=25, zoneOut=9)
            job("REPACK", 5)
            job("REJOIN", 8)
        else:
            row.update(queueAt=2, reserved=2, ready=8, floorOut=22, trip="vehicle", exit=25)
            job("FEEDIN", 2)
    raw["trips"] = [dict(id="vehicle", units=[u["id"] for b in bills for u in b["units"]])]
    raw["ops"].extend(["vehicle", "PRESENT", t, t, t+1, []] for t in range(20, 24))
    raw["ops"].sort(key=lambda item: item[3])
    raw["locks"] = [["plain", "STAGE.1", 2, 8], ["return", "STAGE.1", 8, 10]]
    raw["stock"] = [[0, family, n, n, "SUPPLY"]
                    for family, n in {**params["stock"], **warehouse["supplier"]}.items()]
    raw["stock"].extend([[2, "PALLET", -2, 0, "plain"], [8, "TOTE", -5, 0, "return"],
                         [28800, "PALLET", 2, 2, "SUPPLY"], [28800, "TOTE", 5, 5, "SUPPLY"]])
    return bills, raw, dict(factor=2), params, flow, warehouse


def test_joint_capacity_queue_and_release():
    args = sample()
    result = inspect_capacity(*args)
    assert result["status"] == "PASS"
    assert result["outside"] == dict(peakOrders=1, queuedOrders=1, waitSumS=3, waitMaxS=3)
    zones = result["zones"]
    assert zones["IN"]["peak"] == [366, 9000, 3]
    assert zones["IN"]["usedS"] == [122 * 15, 3000 * 15, 15]
    assert zones["WAIT"]["capacity"] == [10**10, 5 * 10**6, 2]
    assert zones["WAIT"]["peak"] == [244, 6000, 2]
    assert zones["ISO"]["peak"] == [122, 3000, 1]
    assert zones["ISO"]["usedS"][-1] == 14401 - 3
    floor = zones["FLOOR"]
    assert floor["capacity"] == [10**6, 10**6, 2]
    assert floor["peak"] == [24483 + 24000, 8000, 2]
    assert floor["usedS"] == [24483*20 + 24000*16, 4000*36, 36]
    assert floor["utilization"][-1] == 36 / (28800*2)
    assert result["stage"] == dict(capacity=1, peak=1, usedS=8, utilization=8/28800)
    assert result["stock"]["TOTE"] == dict(capacity=5, supplied=10, withdrawn=5, remaining=5)
    assert result["stock"]["LOOSE"]["withdrawn"] == 0
    assert result["handoff"]["windows"] == [[14400, 244, 6000, 2]]
    assert all(key not in json.dumps(result) for key in ["plain", "return", "risk", "other", "vehicle"])


@pytest.mark.parametrize("family", ["SKID", "LOOSE"])
def test_other_carriers_count_units(family):
    args = sample()
    bills, raw, _, _, _, warehouse = args
    warehouse["supplier"][family] = 2
    for unit in bills[1]["units"]:
        unit["carrier"] = family
    for row in raw["stock"]:
        if row[0] == 0 and row[1] == family:
            row[2:4] = [2, 2]
        if row[0] > 0 and row[1] == "TOTE":
            row[1:4] = [family, -2, 0] if row[2] < 0 else [family, 2, 2]
    assert inspect_capacity(*args)["stock"][family]["withdrawn"] == 2


def move_confirm(raw, at):
    raw["orders"][3].update(confirm=at, handed=at+1, zoneOut=at+1)
    hand = next(item for item in raw["ops"] if item[:2] == ["other", "HANDOFF"])
    hand[2:5] = [at, at, at+1]
    raw["last"] = max(at+1, raw["last"])


def test_shared_handoff_quota_and_reset():
    args = sample()
    args[4]["handoff"][-1] = 1
    with pytest.raises(ValueError):
        inspect_capacity(*args)
    move_confirm(args[1], 28800)
    report = inspect_capacity(*args)["handoff"]
    assert report["peak"] == [122, 3000, 1] and report["slots"] == 2
    assert report["windows"] == [[14400, 122, 3000, 1], [28800, 122, 3000, 1]]


@pytest.mark.parametrize("at", [14401, 28800])
def test_handoff_not_on_boundary_or_unexplained_delay(at):
    args = sample()
    move_confirm(args[1], at)
    with pytest.raises(ValueError):
        inspect_capacity(*args)


def test_assessed_at_boundary_must_wait():
    args = sample()
    raw = args[1]
    raw["orders"][3]["assessed"] = 14400
    exam = next(item for item in raw["ops"] if item[:2] == ["other", "EXAM"])
    exam[3:5] = [14399, 14400]
    with pytest.raises(ValueError):
        inspect_capacity(*args)
    move_confirm(raw, 28800)
    assert inspect_capacity(*args)["handoff"]["slots"] == 2


def test_no_trips_or_withdrawals_when_all_are_handed_off():
    args = sample()
    bills, raw = args[:2]
    del bills[:2]
    del raw["orders"][:2]
    # 第二票仍在 3 秒开始收货，此例改为 3 秒时到场，故无需场外排队。
    bills[1]["scans"] = [3]
    raw["orders"][1]["scan"] = 3
    raw["ops"] = [op for op in raw["ops"] if op[0] in ("risk", "other")]
    raw.update(locks=[], stock=raw["stock"][:4], trips=[])
    result = inspect_capacity(*args)
    assert result["zones"]["FLOOR"]["peak"] == [0, 0, 0]
    assert result["stage"]["usedS"] == result["outside"]["queuedOrders"] == 0
    assert result["handoff"]["orders"] == 2


def test_refill_precedes_same_second_withdrawal_and_schedules_another():
    args = sample()
    raw = args[1]
    raw["orders"][0].update(ready=28800, floorOut=28822, exit=28825)
    raw["orders"][1].update(reserved=28800, ready=28810, floorOut=28824, exit=28825, zoneOut=28801)
    raw["locks"] = [["plain", "STAGE.1", 2, 28800], ["return", "STAGE.1", 28800, 28810]]
    for op in raw["ops"]:
        if op[1] == "PRESENT":
            op[2:5] = [t + 28800 for t in op[2:5]]
        if op[1] == "REJOIN":
            op[2:5] = [28800, 28800, 28801]
    raw["ops"].sort(key=lambda item: item[3])
    raw["stock"][-3:] = [[28800, "PALLET", 2, 2, "SUPPLY"], [28800, "TOTE", -5, 0, "return"],
                         [57600, "TOTE", 5, 5, "SUPPLY"]]
    raw["last"] = 57600
    assert inspect_capacity(*args)["stock"]["TOTE"]["remaining"] == 5
    raw["stock"][-3], raw["stock"][-2] = raw["stock"][-2], raw["stock"][-3]
    with pytest.raises(ValueError):
        inspect_capacity(*args)


def test_unexplained_admission_delay():
    args = sample()
    args[3].update(stageCount=2, pools={"STAGE": 2})
    with pytest.raises(ValueError, match="整票预留时刻"):
        inspect_capacity(*args)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_handoff_three_limits(axis):
    args = sample()
    args[4]["handoff"][axis] = 1
    for b in args[0][2:]:
        b.update(declaredMm3=500_000_000, weightG=600_000)
    with pytest.raises(ValueError):
        inspect_capacity(*args)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_floor_each_axis_and_factor(axis):
    args = sample()
    for b in args[0][:2]:
        for u in b["units"]:
            if axis == 0:
                u["mm"][:2] = [500, 500]
            if axis == 1:
                u["grossG"] = 300000
    if axis == 2:
        args[5]["floorLimits"][2] = 2
    with pytest.raises(ValueError):
        inspect_capacity(*args)
    args[2]["factor"] = 1
    assert inspect_capacity(*args)["zones"]["FLOOR"]["peak"][axis] == (1200000, 1200000, 2)[axis]


@pytest.mark.parametrize("change", [
    lambda raw: raw["orders"][0].update(floorOut=21),
    lambda raw: raw["orders"][2].update(floorOut=0),
    lambda raw: raw["orders"][3].update(assessed=0),
    lambda raw: raw["orders"][2].update(zoneOut=14400),
    lambda raw: raw["orders"][2].update(zone="WAIT"),
    lambda raw: raw["orders"][1].update(ready=9),
    lambda raw: raw["orders"][0].update(inOut=2),
    lambda raw: raw["locks"].pop(),
    lambda raw: raw["locks"].append(raw["locks"][0]),
    lambda raw: raw["locks"][0].__setitem__(1, "STAGE.2"),
    lambda raw: raw["locks"][0].__setitem__(3, 22),
    lambda raw: raw["trips"][0]["units"].reverse(),
    lambda raw: raw["trips"][0]["units"].__setitem__(0, "plain.1"),
    lambda raw: raw["ops"].append(["vehicle", "PRESENT", 24, 24, 25, []]),
    lambda raw: raw["ops"].append(["unknown", "HANDOFF", 14400, 14400, 14401, []]),
    lambda raw: raw["stock"].pop(),
    lambda raw: raw["stock"].pop(0),
    lambda raw: raw["stock"][-1].__setitem__(0, 28799),
    lambda raw: raw["stock"][-3].__setitem__(2, -2),
    lambda raw: raw["stock"][-3].__setitem__(3, 1),
    lambda raw: raw["stock"].append([28800, "TOTE", 0, 5, "SUPPLY"]),
    lambda raw: raw.update(last=28799),
])
def test_reject_bad_ledger(change):
    args = sample()
    change(args[1])
    with pytest.raises(ValueError):
        inspect_capacity(*args)
