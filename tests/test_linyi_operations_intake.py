"""收货校核只用小型虚构票、可手算工时和仓容。"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from experiments.linyi_operations import intake_audit as audit


def _case(*rows, branch="return", factor=1):
    design = json.loads(Path(audit.__file__).with_name("design.json").read_text(encoding="utf-8"))
    params = dict(scanS=8, reviewS=212, pools={"RFID": 2}, deadlineS=172800, horizonS=259200, maxS=2592000)
    sc = dict(id={"return": "RETURN", "old": "TIGHT", "strict": "STRICT"}[branch], factor=factor,
              branch=branch, strict=branch == "strict", review=2, clock=0)
    payload = dict(design=design, params=params, tickets=[], variants={branch: []})
    result = dict(id=sc["id"], orders=[], cuts=[], ops=[], locks=[], last=259200, release=False)

    def add(key, path, arrival, *, enter=None, zone_at=None, confirm=None, reserve=None,
            bay=1, n=1, pieces=1, grams=1000, volume=101, exit_at=None, generic=False):
        kind = {"REJOIN": "FORM", "WAIT": "HOLD", "ISO": "HOLD"}.get(path, path)
        old = "HOLD" if path == "REJOIN" else kind
        source = dict(id=key, kind=old, pieces=pieces, weightG=grams, declaredMm3=volume, flags=[],
                      scans=[arrival, 1, 2], route="CONDITIONAL" if kind == "AUTO" else "FORM",
                      reason="FORM_LIMIT" if old == "HOLD" else None, units=[] if old == "HOLD" else [{}])
        payload["tickets"].append(source)
        signals = ["ENERGY_STORAGE"] if path == "ISO" else []
        if generic:
            signals.append("GENERIC_FORM_TERM")
        ticket = dict(source, kind=kind, hard=path == "ISO", generic=generic, reentry=path == "REJOIN",
                      reason=source["reason"] if kind == "HOLD" else None, intakeN=n, signals=signals,
                      units=[] if kind == "HOLD" else [{}])
        payload["variants"][branch].append(ticket)

        def job(name, at, duration, roles):
            resources = [f"{r}.{bay if r == 'RETURNBAY' else 1}" for r in roles.split()]
            result["ops"].append([key, name, at, at, at + duration, resources])
            result["locks"].extend([key, d, at, at + duration] for d in resources)
            return at + duration

        start = arrival if enter is None else enter
        scan = job("UNLOAD", start, 45 + 45*n, "RECV PORTER MOVER")
        screen = job("SCAN", scan, 8, "RFID")
        decision = screen if kind == "AUTO" else job("REVIEW", screen, 212, "REVIEW")
        order = dict(id=key, kind=kind, scan=arrival, inAt=start, scanStart=scan, screen=screen, decision=decision,
                     reason=ticket["reason"], reentry=ticket["reentry"], hold=None, holdArea=None, zone=None,
                     zoneAt=None, zoneOut=None, assessed=None, queueAt=None, reserved=None, confirm=None,
                     handed=None, trip=None, ready=None, exit=None)
        result["orders"].append(order)
        queue_at = decision
        if path in ("WAIT", "ISO", "REJOIN"):
            zone_at = decision if zone_at is None else zone_at
            zone = "ISO" if path == "ISO" else "WAIT"
            crew = "ISOTECH ISOMOVER" if path == "ISO" else "PORTER MOVER"
            hold = job("PUT", zone_at, 30 + 30*n, crew)
            assessed = job("EXAM", hold, 90 + 30*n + 6*pieces, "ISOTECH" if path == "ISO" else "EXPERT")
            order.update(inOut=hold, zoneAt=zone_at, zone=zone, holdArea=zone, hold=hold, assessed=assessed)
            if path == "REJOIN":
                queue_at = job("REPACK", assessed, 150 + 30*pieces, "EXPERT PORTER")
            else:
                confirm = (assessed // 14400 + 1) * 14400 if confirm is None else confirm
                handed = job("HANDOFF", confirm, 60 + 40*n, "RETURNBAY " + crew)
                order.update(confirm=confirm, handed=handed, zoneOut=handed)
                return
        reserve = queue_at if reserve is None else reserve
        fed = job("REJOIN" if path == "REJOIN" else "FEEDIN", reserve, 30 + 30*n, "PORTER MOVER")
        order["zoneOut" if path == "REJOIN" else "inOut"] = fed
        order.update(queueAt=queue_at, reserved=reserve, ready=fed + 10, trip="synthetic", exit=exit_at or fed + 120)

    for i, (path, arrival, options) in enumerate(rows):
        add(f"private{i}", path, arrival, **options)
    for at in (86400, 172800, 259200):
        departed = late = transfers = waiting = 0
        for o in result["orders"]:
            departed += (o["exit"] or 999999) <= at
            late += min(o["exit"] or at, at) > o["scan"] + 172800
            transfers += (o["handed"] or 999999) <= at
            waiting += o["inAt"] > at
        result["cuts"].append([at, departed, len(rows)-departed, late, transfers, waiting])
    return payload, sc, result


def test_four_paths_and_cross_zone_peaks_are_anonymous():
    payload, sc, result = _case(("AUTO", 0, {}), ("FORM", 1000, {}), ("WAIT", 2000, {}),
                                ("ISO", 3000, dict(bay=2)), ("REJOIN", 4000, dict(reserve=5000)))
    result["ops"].reverse()
    result["locks"].reverse()
    before = deepcopy((payload, sc, result))
    report = audit.verify(payload, sc, result)
    assert before == (payload, sc, result)
    assert report["status"] == "PASS" and "private" not in json.dumps(report)
    assert (report["orders"], report["shipped"], report["handed"], report["reentry"], report["hard"]) == (5, 3, 2, 1, 1)
    assert report["zones"]["WAIT"]["peakMm3"] == 244
    assert report["zones"]["ISO"]["peakOrders"] == 1
    assert report["handoff"] == dict(slots=1, peakMm3=244, peakG=2000, peakOrders=2)
    assert report["capacity_peak"]["RETURNBAY"] == 2
    assert result["cuts"][-1] == [259200, 3, 2, 2, 2, 0]


def test_entry_queue_overnight_and_same_second_release():
    case = _case(("AUTO", 86300, {}), ("FORM", 86301, dict(enter=86458)))
    case[0]["design"]["flow"]["limits"]["IN"][2] = 1
    report = audit.verify(*case)
    assert report["zones"]["IN"] == dict(peakMm3=122, peakG=1000, peakOrders=1, queuedPeak=1, queuedOrders=1,
                                       waitMaxS=157, waitSumS=157)
    assert case[2]["cuts"][0] == [86400, 0, 2, 0, 0, 1]
    case[0]["design"]["flow"]["limits"]["IN"][2] = 2
    with pytest.raises(ValueError, match="有可用仓容"):
        audit.verify(*case)


def test_tight_wait_preserves_in_until_put_and_exits_at_handoff():
    case = _case(("WAIT", 0, {}), ("WAIT", 1000, dict(zone_at=14500)), ("AUTO", 2000, dict(enter=14560)),
                 branch="old", factor=2)
    case[0]["design"]["flow"]["limits"].update(WAIT=[2, 2, 2], IN=[1, 1, 1])
    report = audit.verify(*case)
    assert report["zones"]["WAIT"]["waitSumS"] == 14500 - 1310
    assert report["zones"]["IN"]["waitMaxS"] == 14560 - 2000
    assert report["handoff"]["slots"] == 2
    case[2]["orders"][1]["inOut"] = 1310
    with pytest.raises(ValueError):
        audit.verify(*case)


def test_shared_external_quota_no_carry_forward_and_strict_cutoff():
    case = _case(("WAIT", 0, {}), ("ISO", 1000, dict(confirm=28800)))
    case[0]["design"]["flow"]["handoff"][2] = 1
    assert audit.verify(*case)["handoff"]["slots"] == 2
    case[0]["design"]["flow"]["handoff"][2] = 2
    with pytest.raises(ValueError, match="上期移交"):
        audit.verify(*case)
    at_boundary = _case(("WAIT", 14400 - 496, {}))
    assert at_boundary[2]["orders"][0]["assessed"] == 14400
    assert at_boundary[2]["orders"][0]["confirm"] == 28800
    audit.verify(*at_boundary)
    with pytest.raises(ValueError, match="移交确认窗口"):
        audit.verify(*_case(("WAIT", 14400 - 496, dict(confirm=14400))))


@pytest.mark.parametrize("options", [dict(pieces=21), dict(grams=1_000_001), dict(volume=2_000_000_001)])
def test_batch_boundaries(options):
    case = _case(("REJOIN", 0, dict(n=2, **options)))
    audit.verify(*case)
    case[0]["variants"]["return"][0]["intakeN"] = 1
    with pytest.raises(ValueError, match="批次"):
        audit.verify(*case)


@pytest.mark.parametrize("step", ["UNLOAD", "SCAN", "REVIEW", "PUT", "EXAM", "REPACK", "REJOIN", "FEEDIN", "HANDOFF"])
def test_all_ticket_operations_must_use_declared_duration(step):
    case = _case(("REJOIN", 0, {}), ("WAIT", 1000, {}), ("AUTO", 2000, {}))
    if step in ("SCAN", "REVIEW"):
        case[0]["params"][step.lower() + "S"] += 1
    else:
        case[0]["design"]["flow"]["times"][step][0] += 1
    with pytest.raises(ValueError, match=step):
        audit.verify(*case)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_capacity_dimensions_and_iso_tight_reduction(axis):
    case = _case(("ISO", 0, {}), branch="old", factor=2)
    case[0]["design"]["flow"]["limits"]["ISO"][axis] = 1
    if axis < 2:
        field, value = [("declaredMm3", 416_666_667), ("weightG", 500_001)][axis]
        for ticket in (case[0]["tickets"][0], case[0]["variants"]["old"][0]):
            ticket[field] = value
    with pytest.raises(ValueError, match="容量超限"):
        audit.verify(*case)


def test_no_passing_large_order_but_ties_can_be_permuted():
    first = audit._Claim(0, 0, 10, (7, 1, 1))
    large = audit._Claim(1, 10, 30, (5, 1, 1))
    small = audit._Claim(2, 10, 20, (1, 1, 1))
    capacity = (10, 10, 10)
    assert audit._replay([small, large, first], capacity)["queuedPeak"] == 2
    assert audit._replay([small._replace(queued=1), large, first], capacity)["queuedPeak"] == 2
    with pytest.raises(ValueError, match="越序"):
        audit._replay([first, large, small._replace(at=2)], capacity)
    with pytest.raises(ValueError, match="有可用仓容"):
        audit._replay([first, large._replace(at=11)], capacity)


def test_mass_tie_with_large_head_cannot_be_bypassed_in_handoff():
    first = audit._Claim(1, 10, 11, (1, 8, 1))
    large = audit._Claim(2, 20, 21, (1, 9, 1))
    small = audit._Claim(3, 20, 22, (1, 1, 1))
    assert audit._replay([first, large, small], (10, 10, 3), 10)["slots"] == 2
    with pytest.raises(ValueError, match="越序"):
        audit._replay([first, large, small._replace(at=10)], (10, 10, 3), 10)
    with pytest.raises(ValueError, match="容量超限"):
        audit._replay([first, large, small._replace(demand=(1, 2, 1))], (10, 10, 3), 10)


@pytest.mark.parametrize("field,value", [("queueAt", 0), ("scanStart", 1), ("decision", 0), ("assessed", None),
                                         ("zoneOut", 0), ("confirm", 0), ("zone", "ISO"), ("reentry", False),
                                         ("exit", None), ("trip", None), ("scan", False)])
def test_reentry_mutations_rejected(field, value):
    case = _case(("REJOIN", 0, {}))
    case[2]["orders"][0][field] = value
    with pytest.raises(ValueError):
        audit.verify(*case)


def test_safety_and_reentry_origin():
    case = _case(("REJOIN", 0, {}))
    case[0]["tickets"][0]["reason"] = "OTHER"
    with pytest.raises(ValueError, match="不合条件"):
        audit.verify(*case)
    case = _case(("FORM", 0, dict(generic=True)), branch="strict")
    with pytest.raises(ValueError, match="拦截"):
        audit.verify(*case)
    case = _case(("FORM", 0, {}))
    case[0]["variants"]["return"][0]["signals"].append("ENERGY_STORAGE")
    with pytest.raises(ValueError, match="风险"):
        audit.verify(*case)


@pytest.mark.parametrize("field,value", [("id", "BASE"), ("clock", False), ("factor", 2), ("strict", True)])
def test_scenario_switches(field, value):
    case = _case(("WAIT", 0, {}))
    case[1][field] = value
    with pytest.raises(ValueError):
        audit.verify(*case)


def test_new_hard_stop_and_generic_strict_retain_reason_and_zone():
    for path, reason in (("ISO", "SIGNAL"), ("WAIT", "GENERIC")):
        branch = "strict" if path == "WAIT" else "return"
        payload, sc, result = _case((path, 0, dict(generic=path == "WAIT")), branch=branch)
        payload["tickets"][0].update(reason=None, kind="FORM", units=[{}])
        ticket = payload["variants"][branch][0]
        ticket["reason"] = result["orders"][0]["reason"] = reason
        assert audit.verify(payload, sc, result)["zones"][path]["peakOrders"] == 1
        ticket["reason"] = result["orders"][0]["reason"] = "other"
        with pytest.raises(ValueError, match="留置票原因"):
            audit.verify(payload, sc, result)


def test_legacy_flag_cannot_be_lost():
    case = _case(("FORM", 0, {}))
    case[0]["tickets"][0]["flags"].append("risk")
    with pytest.raises(ValueError, match="风险"):
        audit.verify(*case)


@pytest.mark.parametrize("damage", ["missing", "extra_op", "gap", "role", "resource", "lock", "exposure", "exit", "late"])
def test_omissions_corrupted_ops_and_forged_cut(damage):
    case = _case(("AUTO", 0, dict(exit_at=172800)), ("WAIT", 1000, {}))
    result = case[2]
    audit.verify(*case)
    if damage == "missing":
        result["orders"].pop()
    elif damage == "extra_op":
        result["ops"].append(result["ops"][-1])
    elif damage == "gap":
        result["ops"][1][2] -= 1
    elif damage == "role":
        result["ops"][-1][5][-1] = "RECV.1"
    elif damage == "resource":
        result["ops"][0][5][0] = "RECV.3"
    elif damage == "lock":
        result["locks"].pop()
    elif damage == "exposure":
        result["cuts"][2][3] += 1
    elif damage == "exit":
        result["orders"][-1]["exit"] = 1000
    else:
        result["orders"][0]["exit"] += 1
    with pytest.raises(ValueError):
        audit.verify(*case)


def test_resource_queue_requires_busy_combination_and_fifo():
    def replay(queued, start, capacity=1):
        ops = [[k, "SCAN", q, t, t+8, ["RFID.1"]] for k, q, t in zip("abc", queued, start)]
        locks = [[k, roles[0], t, end] for k, _, _, t, end, roles in ops]
        return audit._resources(dict(ops=ops, locks=locks, last=30), dict.fromkeys("abc", dict(zone=None)),
                                {"RFID": capacity})

    assert replay([0, 1, 1], [0, 16, 8])[1]["RFID"] == 1
    with pytest.raises(ValueError, match="越过队首"):
        replay([0, 1, 2], [0, 16, 8])
    with pytest.raises(ValueError, match="有可用资源"):
        replay([0, 1, 2], [0, 8, 16], capacity=2)
    with pytest.raises(ValueError, match="重复占用"):
        replay([0, 1, 2], [0, 7, 16])
