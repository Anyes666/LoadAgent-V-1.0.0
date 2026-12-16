"""仅用人工构造的计划与时刻表，不调用仿真或读取实验材料。"""
import json
from copy import deepcopy

import pytest

from experiments.linyi_own.sweep import audit


DAY = 86400


def _plan(zone, key):
    jobs = []
    iso = zone == "ISO"

    def add(op, seconds, roles):
        jobs.append(dict(op=op, seconds=seconds, roles=roles.split()))

    crew = "ISOTECH ISOMOVER" if iso else "PORTER MOVER"
    add("UNLOAD", 5, "RECV "+crew)
    add("SCAN", 8, "RFID")
    if iso:
        add("REVIEW", 2, "REVIEW")
    else:
        add("DWS", 2, "DWS BELT")
    if zone != "IN":
        add("PUT", 3, crew)
        add("EXAM", 2, "ISOTECH" if iso else "EXPERT")
    if key:
        add("REJOIN", 3, "PORTER MOVER")
        add("REPACK", 4, "EXPERT PORTER")
        add("BUILD", 5, "BENCH PACKBOT")
        add("BIND", 5, "BENCH HAND HOIST")
        add("PUTAWAY", 3, "DOLLY MOVER")
    add("HANDOFF", 10, "RETURNBAY "+crew)
    return dict(zone=zone, bulk=bool(key), jobs=jobs, stock={key: 1} if key else {},
                raw=[1, 10, 1], floor=[6, 15, 1] if key else [0]*3,
                book=[7, 15, 1] if key else [1, 10, 1])


def _trip(call, ids, token=0):
    load = 30 if ids else 0
    end = call+40+load
    return dict(ids=ids, token=token, call=call, arrival=call+10, gate=call+12,
                dock=call+20, load=load, exit=end, free=end+30)


def _case(*items, days=(0,)):
    """每项为到货秒、分区、候选装具、整车叫车秒。相同路径共享计划下标。"""
    keys = list(dict.fromkeys((zone, key) for _, zone, key, _ in items))
    plans = [_plan(*k) for k in keys]
    fallback = [_plan(zone, None) for zone, key in keys]
    roles = "REVIEW TECH INSPECTOR PORTER EXPERT ISOTECH HAND CARRIER".split()
    dock = "YARD DOCK FORK INSPECTOR CARRIER".split()
    names = {*roles, *dock, "PARK", "GATE", "STAGE"}
    names.update(r for p in plans for job in p["jobs"] for r in job["roles"])
    arm = dict(id="OWN", full=True, plans=plans, pools=dict.fromkeys(sorted(names), 5),
               stock=dict(LOOSE=2, TOTE=2, SKID=2), activeDays=list(days),
               limits={k: [100, 100, 5] for k in ("IN", "WAIT", "ISO", "FLOOR", "HAND")})
    rules = dict(roles=roles, dockRoles=dock, gate=5, dock=20, deadline=2*DAY, stop=10*DAY,
                 window=100, station=200, delay=50, decision=100)
    model = dict(horizon=2*DAY, stream=[], rules=rules, truck=dict(quantity=2, response_s=10, turn_s=20),
                 scenarios=[dict(id="EXT", full=False, plans=fallback), arm])
    events, trips = [], []
    for i, (arrival, zone, key, call) in enumerate(items):
        ref = keys.index((zone, key))
        model["stream"].append([arrival, ref])
        starts = [arrival, arrival+5, arrival+13]
        ready = arrival+15
        if zone != "IN":
            starts.extend((ready, ready+3))
            ready += 5
        if key and arrival//DAY in days:
            starts.extend(ready+d for d in [0, 3, 7, 12, 17])
            ready += 20
        if call is None:
            slot = ((ready+10)//100+1)*100
            events.append([ready, ready, slot+50, -1, slot, *starts, ready])
        else:
            events.append([ready, call, call+70, len(trips), -1, *starts, -1])
            trips.append(_trip(call, [i]))
    return model, arm, dict(events=events, trips=trips, last=max((e[2] for e in events), default=0))


def test_mixed_paths_custody_resource_seconds_and_aggregation():
    case = _case((0, "IN", None, None), (0, "ISO", None, None),
                 (0, "WAIT", "LOOSE", None), (0, "WAIT", "TOTE", 100))
    original = deepcopy(case)
    report = audit(*case)
    assert case == original and json.loads(json.dumps(report)) == report
    assert "events" not in report and report["operations"] == 4+6+11+10
    assert [report[k] for k in ("n", "external", "own", "trips", "late", "last")] == [4, 3, 1, 1, 0, 170]
    assert report["peakTokens"] == 1 and report["tokenSeconds"] == 100
    assert report["peakHand"] == [9, 35, 3]
    roles, zones = report["roles"], report["zones"]
    assert roles["STAGE"]["seconds"] == 40
    assert roles["PARK"]["seconds"] == 10 and roles["GATE"]["seconds"] == 5
    assert roles["CARRIER"]["seconds"] == 50 and roles["RETURNBAY"]["seconds"] == 30
    assert zones["IN"]["peak"] == [6, 30, 3]  # 每票向上取整
    assert zones["WAIT"]["seconds"][2] == 10
    assert zones["ISO"]["seconds"][2] == 30
    assert zones["FLOOR"]["peak"] == [16, 30, 2]
    assert zones["FLOOR"]["seconds"][2] == (50-20)+(170-20)
    assert zones["EXTERNAL"]["seconds"][2] == (150-25)+(150-30)+(150-50)


def test_arrival_day_selects_plan_even_if_rejoin_crosses_midnight():
    model, arm, result = _case((DAY-1, "IN", "SKID", DAY+100), (DAY, "IN", "SKID", None))
    assert model["stream"] == [[DAY-1, 0], [DAY, 0]]
    report = audit(model, arm, result)
    assert report["stock"]["SKID"]["total"] == report["own"] == report["external"] == 1
    arm["activeDays"] = [1]
    with pytest.raises(ValueError):
        audit(model, arm, result)


def test_empty_preloaded_trip_counts_for_resources_last_exit_and_extended_token_lease():
    case = _case()
    result = case[2]
    first, second = _trip(100, []), _trip(300, [])
    first["free"] = 300
    result.update(trips=[first, second], last=340)
    report = audit(*case)
    assert report["n"] == 0 and report["trips"] == 2 and report["peakTokens"] == 1
    assert report["tokenSeconds"] == 270 and report["roles"]["DOCK"]["seconds"] == 40
    first["free"] += 1
    with pytest.raises(ValueError, match="令牌"):
        audit(*case)
    second["token"] = 1
    assert audit(*case)["peakTokens"] == 2
    result["last"] = 0
    with pytest.raises(ValueError, match="末车"):
        audit(*case)


def test_d2_fixed_dock_work_is_charged_even_when_no_local_cargo_is_added():
    model, arm, result = _case()
    model["rules"].update(gate=45, dock=415)
    trip = dict(ids=[], token=0, call=100, arrival=110, gate=110, dock=155,
                exit=570, load=0, free=590)
    result.update(trips=[trip], last=570)
    report = audit(model, arm, result)
    assert report["roles"]["DOCK"]["seconds"] == 415
    assert report["roles"]["PARK"]["seconds"] == report["roles"]["GATE"]["seconds"] == 45
    trip.update(load=1, exit=571, free=591)
    result.update(last=571)
    with pytest.raises(ValueError, match="车次"):
        audit(model, arm, result)


def test_global_membership_with_shared_trip_and_external_order_between_members():
    case = _case((0, "WAIT", "LOOSE", 100), (0, "IN", None, None), (1, "IN", "TOTE", 100))
    result = case[2]
    result["trips"].pop()
    result["trips"][0]["ids"] = [2, 0]
    result["events"][2][3] = 0
    result.update(own=2, external=1, onTime=3)
    report = audit(*case)
    assert report["own"] == 2 and report["trips"] == 1
    assert report["roles"]["DOCK"]["seconds"] == 50
    result["trips"][0]["ids"] = [1, 0]
    with pytest.raises(ValueError, match="归属"):
        audit(*case)


@pytest.mark.parametrize("seconds_late", [0, 1])
def test_scan_completion_deadline_is_inclusive(seconds_late):
    case = _case((0, "IN", "SKID", 13+2*DAY-70+seconds_late))
    assert audit(*case)["late"] == seconds_late


def test_slot_boundary_and_release_before_reuse():
    case = _case((0, "IN", None, None), (5, "IN", None, None), (75, "IN", None, None))
    case[1]["pools"]["RECV"] = 1
    report = audit(*case)
    assert report["roles"]["RECV"]["peak"] == 1
    assert report["handWindows"] == 2 and report["peakHand"] == [2, 20, 2]
    case[2]["events"][2][4] = 100
    with pytest.raises(ValueError, match="预约窗"):
        audit(*case)


def test_each_stock_key_has_its_own_rejoin_window():
    case = _case((179, "WAIT", "SKID", None), (180, "WAIT", "SKID", None), (180, "WAIT", "LOOSE", None))
    case[1]["stock"].update(SKID=1, LOOSE=1)
    assert audit(*case)["stock"]["SKID"] == dict(limit=1, total=2, windows=2, peak=1)
    case[0]["rules"]["station"] = 400
    with pytest.raises(ValueError, match="SKID"):
        audit(*case)


def test_external_holding_has_separate_two_window_limit():
    case = _case(*[(t, "IN", None, None) for t in (0, 100, 200)])
    case[1].update(full=False, activeDays=[])
    case[1]["limits"]["HAND"] = [1, 10, 1]
    assert audit(*case)["zones"]["EXTERNAL"]["peak"] == [2, 20, 2]
    case[0]["rules"]["delay"] += 100
    for e in case[2]["events"]:
        e[2] += 100
    case[2]["last"] += 100
    with pytest.raises(ValueError, match="EXTERNAL"):
        audit(*case)


@pytest.mark.parametrize("resource", ["RFID", "PORTER", "PACKBOT", "STAGE", "IN", "WAIT", "ISO", "FLOOR", "HAND"])
def test_simultaneous_conflicts(resource):
    item = (0, "ISO", None, None) if resource == "ISO" else (0, "WAIT", "SKID", None)
    case = _case(item, item)
    if resource in case[1]["limits"]:
        case[1]["limits"][resource][1] = 15
    else:
        case[1]["pools"][resource] = 1
    with pytest.raises(ValueError, match=resource):
        audit(*case)


@pytest.mark.parametrize("role", ["PARK", "GATE", "DOCK", "FORK", "INSPECTOR", "YARD", "CARRIER"])
def test_preloaded_trip_competes_with_local_trip(role):
    case = _case((0, "WAIT", "SKID", 100))
    case[2]["trips"].append(_trip(100, [], token=1))
    case[1]["pools"][role] = 1
    with pytest.raises(ValueError, match=role):
        audit(*case)


@pytest.mark.parametrize("mutate", [
    lambda m, a, r: m["stream"][0].__setitem__(0, m["horizon"]),
    lambda m, a, r: m["stream"][0].__setitem__(1, -1),
    lambda m, a, r: a["plans"][0]["stock"].update(TOTE=1),
    lambda m, a, r: a["plans"][0]["jobs"][0]["roles"].pop(),
    lambda m, a, r: r["events"][0].__setitem__(0, 39),
    lambda m, a, r: r["events"][0].__setitem__(1, 39),
    lambda m, a, r: r["events"][0].__setitem__(3, False),
    lambda m, a, r: r["events"][0].__setitem__(6, 4),
    lambda m, a, r: r["events"][0].__setitem__(-1, 40),
    lambda m, a, r: r["trips"][0].update(ids=[]),
    lambda m, a, r: r["trips"][0].update(ids=[0, 0]),
    lambda m, a, r: r["trips"][0].update(arrival=111),
    lambda m, a, r: r["trips"][0].update(gate=116),
    lambda m, a, r: r["trips"][0].update(exit=171),
    lambda m, a, r: r["trips"][0].update(free=189),
    lambda m, a, r: r["trips"][0].update(token=2),
    lambda m, a, r: r.update(own=0),
    lambda m, a, r: r.update(onTime=0),
])
def test_invalid_traces_rejected(mutate):
    case = _case((0, "WAIT", "LOOSE", 100))
    mutate(*case)
    with pytest.raises(ValueError):
        audit(*case)
