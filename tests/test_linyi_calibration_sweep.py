"""只构造事件，不调用仿真、企业输入或历史结果。"""
import json

import pytest

from experiments.linyi_calibration import flow, sweep


def _case(*rows):
    """每项给出到货秒、路径、自营叫车秒（可选）。连续作业，不设排队。"""
    bills = [dict(raw=[1, 10, 1], area=6, packed=[7, 15, 1], kind="SKID",
                  bulk=path == "BULK", units=[{}] if path == "BULK" else [],
                  channel="ISO" if path == "ISO" else "STANDARD", hard=path == "ISO",
                  requiresDeclaration=path in ("WAIT", "BULK"), auto=True,
                  intakeN=1, pieces=1, stop="private-stop") for _, path, *_ in rows]
    plans = flow.rows(bills, True)
    names = {"STAGE", "PARK", "GATE", *flow.DOCK, *flow.PEOPLE}
    names.update(r for p in plans for j in p["jobs"] for r in j["roles"])
    arm = dict(full=True, plans=plans, pools=dict.fromkeys(names, 4), stock={"SKID": 4, "TOTE": 0},
               limits={k: [100, 100, 4] for k in ("IN", "ISO", "WAIT", "FLOOR", "HAND")})
    rules = flow.runtime()
    data = dict(truck=dict(quantity=2, turn_s=100, response_s=20), horizon=86400,
                stream=[[v[0], i] for i, v in enumerate(rows)], templates=bills, rules=rules)
    events, trips = [], []
    clock = {0, data["horizon"]}
    for i, (t, _, *self_call) in enumerate(rows):
        starts = []
        clock.add(t)
        for job in plans[i]["jobs"][:-1]:
            starts.append(t)
            t += job["seconds"]
            clock.add(t)
        if self_call:
            call, = self_call
            arrival, gate, dock = call+20, call+30, call+80
            end = dock+rules["dock"]+100
            events.append([t, call, end, len(trips), -1, *starts, -1])
            trips.append(dict(ids=[i], token=0, call=call, arrival=arrival, gate=gate,
                              dock=dock, exit=end, load=100))
            clock.update((call, arrival, gate, gate+rules["gate"], dock, end))
        else:
            finish = t+100
            slot = (finish//rules["window"]+1)*rules["window"]
            end = slot+rules["delay"]
            events.append([t, t, end, -1, slot, *starts, t])
            clock.update((finish, slot, end))
    last = max(e[2] for e in events)
    clock.update(range(rules["decision"], last+1, rules["decision"]))
    return data, arm, dict(events=events, trips=trips, last=last), sorted(clock)


def test_empty_round_must_match_phase_even_when_no_ticket_is_ready():
    case = _case((83000,"IN"))
    case[0]["rules"].update(decision=43200,offset=14400)
    assert 57600 not in case[3]
    with pytest.raises(ValueError,match="评审轮"):
        sweep.audit(*case)
    case[3].append(57600)
    case[3].sort()
    assert sweep.audit(*case)["orders"]==1
    case[0]["rules"]["offset"]=1
    with pytest.raises(ValueError,match="偏移"):
        sweep.audit(*case)


def test_resources_reconstruct_custody_and_paid_time():
    case = _case((0, "IN"), (0, "WAIT"), (0, "ISO"), (0, "BULK", 43200))
    report = sweep.audit(*case)
    assert report["orders"] == 4 and report["selfOrders"] == 1
    assert report["laborSeconds"] == 190 + 376*2 + 731 + 515*2
    assert report["pools"]["STAGE"]["seconds"] == 390
    assert report["pools"]["PARK"]["seconds"] == 60
    assert report["pools"]["GATE"]["seconds"] == 45
    assert report["pools"]["INSPECTOR"]["seconds"] == 515
    assert report["pools"]["RETURNBAY"]["seconds"] == 300
    assert report["fleet"] == dict(limit=2, peak=1, seconds=695)
    zones = report["zones"]
    assert zones["IN"]["peak"] == [6, 30, 3]  # 每票进位
    assert zones["IN"]["seconds"][2] == 214+114*2
    assert zones["ISO"]["seconds"][2] == 400
    assert zones["WAIT"]["seconds"][2] == 286+186
    assert zones["FLOOR"]["total"] == [8, 15, 1]
    assert zones["FLOOR"]["seconds"][2] == 43795-300
    assert zones["EXTERNAL"]["seconds"][2] == 21600*3-214-400*2
    assert report["hand"] == dict(limit=[100, 100, 4], peak=[3, 30, 3], total=[3, 30, 3], windows=1)
    assert report["stock"]["TOTE"]["total"] == 0
    assert "private-" not in json.dumps(report)


def test_release_before_reuse_and_strict_next_purchase_window():
    case = _case((0, "IN"), (90, "IN"), (14400-214, "IN"))
    case[1]["pools"]["RECV"] = 1
    report = sweep.audit(*case)
    assert report["pools"]["RECV"]["peak"] == 1
    assert report["hand"]["peak"] == [2, 20, 2]
    assert report["hand"]["windows"] == 2
    assert report["zones"]["EXTERNAL"]["peak"] == [3, 30, 3]
    case[2]["events"][-1][4] = 14400
    with pytest.raises(ValueError, match="预约窗"):
        sweep.audit(*case)


def test_rejoin_controls_replenishment_and_handoff_releases_floor():
    case = _case((28499, "BULK"), (28500, "BULK"))
    case[1]["stock"]["SKID"] = 1
    report = sweep.audit(*case)
    assert report["stock"]["SKID"] == dict(limit=1, peak=1, total=2, windows=2)
    assert report["zones"]["FLOOR"]["seconds"][2] == 490*2
    assert report["hand"]["peak"] == [14, 30, 2]
    case[0]["rules"]["station"] += 1
    with pytest.raises(ValueError, match="物料"):
        sweep.audit(*case)


def test_buy_only_clock_terminal_counts_and_external_two_windows():
    case = _case((0, "IN"), (14400, "IN"), (28800, "IN"))
    data, arm, result, clock = case
    arm["full"] = False
    arm["limits"]["HAND"] = [1, 10, 1]
    result.update(own=0, external=3, onTime=3)
    assert sweep.audit(*case)["zones"]["EXTERNAL"]["peak"] == [2, 20, 2]
    clock.remove(43200)
    with pytest.raises(ValueError, match="预约窗"):
        sweep.audit(*case)
    # 延长外部停留，三班重叠。每班预约均合法，外部容量仍须独立拒绝。
    data["rules"]["delay"] += 14400
    for row in result["events"]:
        row[2] += 14400
    result["last"] += 14400
    with pytest.raises(ValueError, match="EXTERNAL"):
        sweep.audit(data, arm, result, sorted({*clock, 43200, result["last"]}))


@pytest.mark.parametrize("resource", ["RECV", "STAGE", "IN", "WAIT", "ISO", "FLOOR", "HAND"])
def test_caps_include_competing_channels_and_each_dimension(resource):
    kind = "ISO" if resource == "ISO" else "BULK"
    case = _case((0, kind), (0, "ISO" if resource == "HAND" else kind))
    if resource in ("RECV", "STAGE"):
        case[1]["pools"][resource] = 1
    else:
        case[1]["limits"][resource][1] = 15
    with pytest.raises(ValueError, match=resource):
        sweep.audit(*case)


def test_token_cooldown_checks_each_token_and_allows_exact_reuse():
    case = _case((0, "BULK", 43200), (900, "BULK", 86400))
    case[0]["truck"]["turn_s"] = 43200-595
    assert sweep.audit(*case)["fleet"]["peak"] == 1
    case[0]["truck"]["turn_s"] += 1
    with pytest.raises(ValueError, match="周转"):
        sweep.audit(*case)
    case[2]["trips"][1]["token"] = 1
    assert sweep.audit(*case)["fleet"]["peak"] == 2


@pytest.mark.parametrize("mutate", [
    lambda d, a, r, c: d["stream"][0].__setitem__(0, d["horizon"]),
    lambda d, a, r, c: r["events"][0].__setitem__(0, 689),
    lambda d, a, r, c: r["events"][0].__setitem__(6, 89),
    lambda d, a, r, c: r["events"][0].__setitem__(3, False),
    lambda d, a, r, c: r["events"][0].__setitem__(-1, 690),
    lambda d, a, r, c: r["events"][0].__setitem__(1, 43201),
    lambda d, a, r, c: r.update(last=r["last"]-1),
    lambda d, a, r, c: r.update(own=0),
    lambda d, a, r, c: r.update(onTime=0),
    lambda d, a, r, c: r.update(external=1),
    lambda d, a, r, c: r["trips"][0]["ids"].append(0),
    lambda d, a, r, c: r["trips"].clear(),
    lambda d, a, r, c: r["trips"][0].update(dock=86473),
    lambda d, a, r, c: r["trips"][0].update(token=2),
    lambda d, a, r, c: a["plans"][0].update(zone="ISO"),
    lambda d, a, r, c: a["plans"][0]["jobs"][0]["roles"].pop(),
    lambda d, a, r, c: a["plans"][0]["stock"].update(SKID=-1),
    lambda d, a, r, c: c.remove(86475),  # 门检结束
    lambda d, a, r, c: c.remove(43200),  # 空轮
    lambda d, a, r, c: c.remove(98),     # 扫描结束
    lambda d, a, r, c: c.append(c[-1]),
])
def test_invalid_traces_fail_closed(mutate):
    case = _case((0, "BULK", 86400))
    mutate(*case)
    with pytest.raises(ValueError):
        sweep.audit(*case)
