"""用合成事件直接复核 D1 的队列准入和预约时序。"""
import pytest

from experiments.linyi_calibration import discipline, flow


DAY = 86400
WINDOW = 120


def _case(*rows, direct=()):
    """每行指定到货秒、路径、卸货开工秒和可选的交接秒。中间工序连续。"""
    bills = []
    for _, path, *_ in rows:
        bills.append(dict(raw=[1, 10, 1], area=6, packed=[7, 15, 1], kind="SKID",
                          bulk=path == "BULK", units=[{}] if path == "BULK" else [],
                          channel="ISO" if path == "ISO" else "STANDARD", hard=path == "ISO",
                          requiresDeclaration=path == "BULK", auto=True, intakeN=1, pieces=1,
                          stop="synthetic-stop"))
    plans = flow.rows(bills, True)
    roles = {role for plan in plans for job in plan["jobs"] for role in job["roles"]}
    arm = dict(full=True, corridor=False, templates=bills, plans=plans,
               pools=dict.fromkeys(roles | {"STAGE"}, 4), stock={"SKID": 4},
               limits={key: [100, 100, 4] for key in ("IN", "ISO", "WAIT", "FLOOR", "HAND")})
    data = dict(stream=[(row[0], i) for i, row in enumerate(rows)],
                rules=dict(offset=WINDOW, decision=DAY, station=DAY, window=WINDOW, dockRoles=flow.DOCK))
    ticks = {0}
    events, trips = [], []
    for i, (arrival, _, unload, *handoff) in enumerate(rows):
        ticks.add(arrival)
        t = unload
        starts = []
        for job in plans[i]["jobs"][:-1]:
            starts.append(t)
            ticks.add(t)
            t += job["seconds"]
        ready = t
        ticks.add(ready)
        call = handoff[0] if handoff else ready
        ticks.add(call)
        if i in direct:
            exit_at = call + 500
            events.append([ready, call, exit_at, len(trips), -1, *starts, -1])
            trips.append(dict(ids=[i], exit=exit_at))
            ticks.add(exit_at)
        else:
            done = call + plans[i]["jobs"][-1]["seconds"]
            wave = (done // WINDOW + 1) * WINDOW
            events.append([ready, call, wave, -1, wave, *starts, call])
            ticks.update((done, wave))
    ticks.update(range(0, max(ticks) + 1, WINDOW))
    return data, arm, dict(events=events, trips=trips), sorted(ticks)


def test_blocked_intake_head_allows_another_physical_queue_to_start():
    case = _case((0, "IN", 0), (1, "IN", 214), (2, "ISO", 2))
    case[1]["limits"]["IN"] = [2, 10, 1]
    report = discipline.replay(*case)
    assert report["arrivals"] == report["jobs"]["UNLOAD"] == 3
    assert report["passedOlderBlocked"] == report["positiveWait"] == 1
    case[2]["events"][2][5] = 214
    with pytest.raises(ValueError, match="D1 admission differs at UNLOAD"):
        discipline.replay(*case)


def test_lighter_ticket_waits_behind_blocked_head_in_same_queue():
    case = _case((0, "IN", 0), (1, "IN", 214), (2, "IN", 214))
    arm = case[1]
    arm["limits"]["IN"] = [6, 30, 3]
    arm["plans"][0]["raw"][1] = arm["plans"][1]["raw"][1] = 20
    report = discipline.replay(*case)
    assert report["positiveWait"] == 2
    assert report["passedOlderBlocked"] == 0
    case[2]["events"][2][5] = 2
    with pytest.raises(ValueError, match="D1 admission differs at UNLOAD"):
        discipline.replay(*case)


def test_release_and_tied_arrivals_at_same_tick_preserve_admission_order():
    case = _case((0, "IN", 0), (90, "ISO", 90), (90, "IN", 180))
    case[1]["pools"]["RECV"] = 1
    assert discipline.replay(*case)["positiveWait"] == 1
    iso, intake = case[2]["events"][1:]
    iso[5], intake[5] = intake[5], iso[5]
    with pytest.raises(ValueError, match="D1 admission differs at UNLOAD"):
        discipline.replay(*case)


@pytest.mark.parametrize("admission", ["before-arrival", "before-predecessor-finishes"])
def test_logged_start_cannot_advance_admission(admission):
    case = _case((10, "IN", 10))
    assert discipline.replay(*case)["startTimes"] == 4
    _, _, result, ticks = case
    event = result["events"][0]
    if admission == "before-arrival":
        event[5] = 0
        operation = "UNLOAD"
    else:
        event[6] = 99
        ticks.insert(ticks.index(100), 99)
        operation = "SCAN"
    with pytest.raises(ValueError, match=f"D1 admission differs at {operation}"):
        discipline.replay(*case)


def test_handoff_at_window_boundary_books_strictly_next_window():
    case = _case((26, "IN", 26))
    event = case[2]["events"][0]
    assert event[1] == 140 and event[4] == 360
    assert discipline.replay(*case)["jobs"]["HANDOFF"] == 1
    event[4] = 240
    with pytest.raises(ValueError, match="unmatched booking"):
        discipline.replay(*case)


def test_missing_service_pulse_is_rejected_even_without_activity_at_tick():
    case = _case((130, "IN", 130))
    assert discipline.replay(*case)["arrivals"] == 1
    case[3].remove(WINDOW)
    with pytest.raises(ValueError, match="D1 pulses"):
        discipline.replay(*case)


def test_full_booking_requires_exact_wake_before_next_regular_pulse():
    case = _case((0, "IN", 0), (1, "IN", 1, 140))
    case[1]["limits"]["HAND"] = [1, 10, 1]
    report = discipline.replay(*case)
    assert report["positiveWait"] == 1
    assert report["saturatedBookings"] > 0
    case[3].remove(140)
    with pytest.raises(ValueError, match="missed booking wake"):
        discipline.replay(*case)


def test_daily_review_includes_ready_at_cutoff_but_excludes_one_second_late():
    appointment = DAY + WINDOW
    arrival = appointment - 690
    case = _case((arrival, "BULK", arrival, appointment),
                 (arrival + 1, "BULK", arrival + 1), direct=(0,))
    report = discipline.replay(*case)
    assert report["rounds"] == report["direct"] == report["jobs"]["HANDOFF"] == 1
    assert report["empty"] == 0
    case[2]["events"][0][1] -= 1
    with pytest.raises(ValueError, match="direct review"):
        discipline.replay(*case)
