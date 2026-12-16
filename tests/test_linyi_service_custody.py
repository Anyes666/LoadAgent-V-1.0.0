import json
from copy import deepcopy

import pytest

from experiments.linyi_service.custody import DAY, analyze
from experiments.linyi_service.lease_check import inspect_leases
from experiments.linyi_service.timeline import snapshot


def _order(key, arrival, admission, scan_start, *, handed=None, exited=None, staged=None, released=None):
    return dict(id=key, scan=arrival, inAt=admission, scanStart=scan_start, handed=handed,
                exit=exited, reserved=staged, floorOut=released)


@pytest.fixture
def arm():
    orders = [
        _order("secret-early-handoff", 0, 2, 20, handed=120),
        _order("secret-late-handoff", 1, 2, 9, handed=2 * DAY + 11),
        _order("secret-exact-deadline", 10, 11, 25, exited=2 * DAY + 25, staged=50, released=2 * DAY + 1),
        _order("secret-pending", 7, 8, 10, exited=3 * DAY + 11, staged=20, released=3 * DAY + 10),
        _order("secret-after-cut", DAY + 1, DAY + 2, DAY + 3, handed=DAY + 10),
        _order("secret-outside", 16, DAY + 5, DAY + 6, exited=2 * DAY, staged=DAY + 8, released=2 * DAY - 1),
        _order("secret-not-yet-scanned", 100, 200, 2 * DAY + 3, exited=2 * DAY + 4,
               staged=2 * DAY + 3, released=2 * DAY + 4),
    ]
    ops = [
        ["secret-crossing", "MOVE", DAY - 100, DAY - 10, DAY + 5, ["FORK.1", "PORTER.1", "PORTER.2"]],
        ["secret-next", "EXAM", DAY, DAY, DAY + 3, ["EXPERT.1"]],
        ["secret-drive", "DRIVE", 0, 0, DAY + 1, []],
    ]
    locks = [["secret-crossing", "FORK.1", DAY - 20, DAY + 10],
             ["secret-crossing", "PORTER.1", DAY - 10, DAY + 5],
             ["secret-crossing", "PORTER.2", DAY - 10, DAY + 5],
             ["secret-next", "EXPERT.1", DAY, DAY + 3]]
    last = 3 * DAY + 15
    people = ["PORTER", "EXPERT", "REVIEW"]
    pools = {"PORTER": 2, "EXPERT": 1, "FORK": 1, "REVIEW": 1}
    roles = inspect_leases(ops, locks, pools, set(people), last)["roles"]
    cuts = [snapshot(orders, t, 2 * DAY) for t in (DAY, 2 * DAY, 3 * DAY)]
    return dict(orders=orders, ops=ops, locks=locks, roles=roles, people=people, last=last, cuts=cuts)


def test_partition_and_two_clocks(arm):
    before = deepcopy(arm)
    result = analyze(arm)
    assert result["ordersN"] == 7
    cuts = result["cuts"]
    first = cuts["24h"]
    assert first["counts"] == {
        "notArrived": 1, "outsideAwaitingAdmission": 1, "insidePending": 4,
        "externalHandoff": 1, "normallyExited": 0, "arrived": 6, "admitted": 5,
        "pending": 5, "staged": 2, "scanStarted": 4,
    }
    assert first["clocks"]["simulatedScanStart"] == {
        "denominator": {"pending": 3, "normallyExited": 0, "externalHandoff": 1},
        "overdue": {"pending": 0, "normallyExited": 0, "externalHandoff": 0},
        "started": 4, "notStarted": 3,
    }
    assert cuts["48h"]["counts"]["normallyExited"] == 1  # 离场等于截面时计入。
    assert cuts["48h"]["native"]["arrivalClockOverdueIncludingAgingAfterHandoff"] == 0  # 恰等阈值。
    at72 = cuts["72h"]
    assert at72["counts"]["pending"] == 1
    assert at72["native"]["arrivedNotNormallyExited"] == 4
    assert at72["native"]["arrivalClockOverdueIncludingAgingAfterHandoff"] == 4
    assert at72["clocks"]["estimatedArrival"]["overdue"] == dict(pending=1, normallyExited=1, externalHandoff=1)
    assert at72["clocks"]["simulatedScanStart"]["overdue"] == dict(pending=1, normallyExited=0, externalHandoff=1)
    last = cuts["last"]
    assert (last["counts"]["pending"], last["counts"]["normallyExited"], last["counts"]["externalHandoff"]) == (0, 4, 3)
    assert last["clocks"]["simulatedScanStart"]["overdue"] == dict(pending=0, normallyExited=1, externalHandoff=1)
    assert last["native"] is None
    assert arm == before
    assert "secret" not in json.dumps(result, allow_nan=False)


def test_service_clip_counts_instance_seconds_and_keeps_idle_out(arm):
    result = analyze(arm)
    assert result["fullRunRolesVerified"] is True
    assert result["cuts"]["24h"]["work"] == {
        "directPersonSByRole": dict(EXPERT=0, PORTER=20, REVIEW=0),
        "directPersonS": 20, "forkEffectiveS": 10,
        "fullRunMinusCut": dict(directPersonSByRole=dict(EXPERT=3, PORTER=10, REVIEW=0),
                                directPersonS=13, forkEffectiveS=5),
    }
    assert result["cuts"]["last"]["work"]["forkEffectiveS"] == 15
    assert result["cuts"]["last"]["work"]["fullRunMinusCut"]["directPersonS"] == 0


def test_custom_deadline_does_not_change_the_frozen_native_cut(arm):
    result = analyze(arm, deadline=100)
    assert (result["deadlineS"], result["nativeDeadlineS"]) == (100, 2 * DAY)
    first = result["cuts"]["24h"]
    assert first["clocks"]["estimatedArrival"]["overdue"]["externalHandoff"] == 1
    assert first["clocks"]["simulatedScanStart"]["overdue"]["externalHandoff"] == 0
    assert first["native"]["arrivalClockOverdueIncludingAgingAfterHandoff"] == 0


def test_clearance_may_coincide_with_the_last_native_cut(arm):
    arm["last"] = 3 * DAY
    arm["orders"][3].update(exit=3 * DAY, floorOut=3 * DAY - 1)
    arm["cuts"][2] = snapshot(arm["orders"], 3 * DAY, 2 * DAY)
    cuts = analyze(arm)["cuts"]
    assert cuts["72h"] == cuts["last"]


@pytest.mark.parametrize("corruption,message", [
    (lambda a: a["orders"][0].update(exit=2), "外部移交时序"),
    (lambda a: a["orders"][1].update(id=a["orders"][0]["id"]), "订单标识"),
    (lambda a: a["roles"]["FORK"].update(serviceS=30), "arm.roles"),
    (lambda a: a["cuts"][2].__setitem__(3, 3), "原生截面 72h"),
    (lambda a: a["cuts"].reverse(), "原生截面顺序"),
])
def test_rejects_inconsistent_source(arm, corruption, message):
    corruption(arm)
    before = deepcopy(arm)
    with pytest.raises(ValueError, match=message):
        analyze(arm)
    assert before == arm
