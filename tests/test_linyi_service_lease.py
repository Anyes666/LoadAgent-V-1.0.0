"""用合成事件检验资源排他、作业覆盖与人时归属。"""

from copy import deepcopy

import pytest

from experiments.linyi_service.lease_check import inspect_leases


def test_resource_time_queue_and_labor_are_counted_at_their_own_grains():
    pools = {"DOCK": 2, "CREW": 2, "CLERK": 1, "STAGE": 1, "BELT": 1}
    ops = [
        ["A", "UNLOAD", 0, 2, 5, ["DOCK.1", "CREW.1", "CLERK.1"]],
        ["B", "UNLOAD", 2, 4, 6, ["DOCK.2", "CREW.2"]],
        ["A", "LOAD", 5, 5, 7, ["DOCK.1", "CREW.1"]],
        ["C", "DRIVE", 0, 0, 8, []],
        ["B", "BOOK", 6, 6, 7, ["CLERK.1"]],
    ][::-1]
    locks = [
        ["A", "DOCK.1", 0, 8], ["B", "DOCK.2", 4, 8],
        ["A", "CREW.1", 2, 7], ["B", "CREW.2", 3, 6],
        ["A", "CLERK.1", 2, 5], ["B", "CLERK.1", 6, 7],
        ["D", "STAGE.1", 0, 8],
    ][::-1]
    before = deepcopy((ops, locks, pools))
    result = inspect_leases(ops, locks, pools, {"CREW", "CLERK"}, 8)
    roles = result["roles"]
    assert result["byOwner"] == {"A": 8, "B": 3, "C": 0, "D": 0}
    assert result["personS"] == sum(row["personS"] for row in roles.values()) == 11
    assert (result["opsN"], result["lockN"]) == (5, 7)
    assert result["byOp"] == {
        "UNLOAD": dict(operations=2, serviceS=5, queueS=4, personS=8),
        "LOAD": dict(operations=1, serviceS=2, queueS=0, personS=2),
        "DRIVE": dict(operations=1, serviceS=8, queueS=0, personS=0),
        "BOOK": dict(operations=1, serviceS=1, queueS=0, personS=1),
    }
    assert roles == {
        "DOCK": dict(capacity=2, serviceS=7, lockedS=12, lockedIdleS=5, peakLocked=2, peakService=2, personS=0),
        "CREW": dict(capacity=2, serviceS=7, lockedS=8, lockedIdleS=1, peakLocked=2, peakService=2, personS=7),
        "CLERK": dict(capacity=1, serviceS=4, lockedS=4, lockedIdleS=0, peakLocked=1, peakService=1, personS=4),
        "STAGE": dict(capacity=1, serviceS=0, lockedS=8, lockedIdleS=8, peakLocked=1, peakService=0, personS=0),
        "BELT": dict(capacity=1, serviceS=0, lockedS=0, lockedIdleS=0, peakLocked=0, peakService=0, personS=0),
    }
    assert (ops, locks, pools) == before


def test_adjacent_use_and_handoff_share_no_seconds():
    ops = [
        ["A", "WORK", 0, 0, 1, ["CREW.1"]],
        ["A", "WORK", 0, 1, 2, ["CREW.1"]],
        ["B", "WORK", 0, 2, 3, ["CREW.1"]],
    ]
    locks = [["B", "CREW.1", 2, 3], ["A", "CREW.1", 0, 2]]
    result = inspect_leases(ops, locks, {"CREW": 1}, {"CREW"}, 3)
    assert result["roles"]["CREW"]["peakService"] == result["roles"]["CREW"]["peakLocked"] == 1
    assert result["byOp"]["WORK"] == dict(operations=3, serviceS=3, queueS=3, personS=3)


def test_empty_window_and_explicit_stage_service():
    assert inspect_leases([], [], {}, set(), 0) == dict(
        roles={}, byOwner={}, byOp={}, personS=0, opsN=0, lockN=0,
    )
    stage = inspect_leases(
        [["A", "STORE", 0, 0, 1, ["STAGE.1"]]], [["A", "STAGE.1", 0, 1]],
        {"STAGE": 1}, frozenset(), 1,
    )["roles"]["STAGE"]
    assert stage == dict(capacity=1, serviceS=1, lockedS=1, lockedIdleS=0, peakLocked=1, peakService=1, personS=0)


@pytest.mark.parametrize("asset", ["CREW.0", "CREW.2", "CREW.-1", "CREW.01", "CREW.１", "CREW.1.1", "UNKNOWN.1", 1, []])
def test_malformed_or_out_of_capacity_asset(asset):
    with pytest.raises(ValueError, match="资源实例编号无效"):
        inspect_leases([["A", "WORK", 0, 0, 1, [asset]]], [], {"CREW": 1}, {"CREW"}, 1)


@pytest.mark.parametrize("ops,locks,error", [
    ([["A", "WORK", 0, 0, 1, ["CREW.1"]]], [], "作业缺少同主体资源占用覆盖"),
    ([["A", "WORK", 0, 0, 1, ["CREW.1"]]], [["B", "CREW.1", 0, 1]], "作业缺少同主体资源占用覆盖"),
    ([["A", "WORK", 0, 0, 2, ["CREW.1"]]], [["A", "CREW.1", 0, 1]], "作业缺少同主体资源占用覆盖"),
    ([["A", "WORK", 0, 0, 2, ["CREW.1"]]], [["A", "CREW.1", 0, 1], ["A", "CREW.1", 1, 2]],
     "作业缺少同主体资源占用覆盖"),
    ([["A", "WORK", 0, 0, 1, ["CREW.1", "CREW.1"]]], [["A", "CREW.1", 0, 1]], "重复使用同一资源实例"),
    ([["A", "WAIT", 0, 0, 1, []], ["A", "DRIVE", 0, 0, 2, []]], [], r"ops\[1\] 区间重叠"),
    ([["A", "WAIT", 0, 0, 1, []]] * 2, [], r"ops\[1\] 区间重叠或重复"),
    ([], [["A", "CREW.1", 0, 2], ["B", "CREW.1", 1, 2]], r"locks\[1\] 区间重叠"),
    ([], [["A", "CREW.1", 0, 2]] * 2, r"locks\[1\] 区间重叠或重复"),
    ([["A", "WORK", 0, 0, 1, ["CREW.1"]]], [["A", "CREW.1", 0, 1], ["A", "CREW.1", 1, 2]],
     r"locks\[1\] 占用区间缺少同主体作业"),
    ([["A", "DRIVE", -1, 0, 1, []]], [], "作业时间无效"),
    ([["A", "DRIVE", False, 0, 1, []]], [], "作业时间无效"),
    ([["A", "DRIVE", 1, 0, 1, []]], [], "作业时间无效"),
    ([["A", "DRIVE", 0, 1, 1, []]], [], "作业时间无效"),
    ([["A", "DRIVE", 0, 1, 3, []]], [], "作业时间无效"),
    ([[None, "DRIVE", 0, 0, 1, []]], [], "作业主体或动作名称无效"),
    ([["A", "", 0, 0, 1, []]], [], "作业主体或动作名称无效"),
    ([["A", "WORK", 0, 0, 1, "CREW.1"]], [], "数组格式无效"),
    ([], [["A", "STAGE.1", -1, 1]], "占用时间无效"),
    ([], [["A", "STAGE.1", 0, 1.0]], "占用时间无效"),
    ([], [["A", "STAGE.1", 0, 3]], "占用时间无效"),
    ([], [["A", "STAGE.1", 1, 1]], "占用时间无效"),
    ([], [["A", "STAGE.1", 1]], "数组格式无效"),
])
def test_invalid_event_records_fail_closed(ops, locks, error):
    with pytest.raises(ValueError, match=error):
        inspect_leases(ops, locks, {"CREW": 1, "STAGE": 1}, {"CREW"}, 2)


@pytest.mark.parametrize("pools,human,until,error", [
    ({}, set(), -1, "until"),
    ({}, set(), True, "until"),
    ({}, set(), 1.0, "until"),
    ({"CREW": -1}, set(), 1, "pools"),
    ({"CREW": True}, set(), 1, "pools"),
    ({"CREW.1": 1}, set(), 1, "pools"),
    ({"CREW": 1}, {"MISSING"}, 1, "human"),
    ({"CREW": 1}, ["CREW"], 1, "human"),
])
def test_invalid_configuration(pools, human, until, error):
    with pytest.raises(ValueError, match=error):
        inspect_leases([], [], pools, human, until)
