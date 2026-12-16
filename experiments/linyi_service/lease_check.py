"""独立复核原生作业、资源占用与有效人工秒。"""

from bisect import bisect_right
from collections import Counter, defaultdict
from operator import itemgetter


def _name(value):
    return type(value) is str and bool(value) and value == value.strip()


def _array(value, field, length=None):
    if type(value) is not list or (length is not None and len(value) != length):
        raise ValueError(f"{field} 数组格式无效")


def _role(asset, pools, field):
    if type(asset) is str:
        role, _, ordinal = asset.partition(".")
        if role in pools and ordinal.isascii() and ordinal.isdecimal() and ordinal[0] != "0":
            try:
                if int(ordinal) <= pools[role]:
                    return role
            except ValueError as exc:
                raise ValueError(f"{field} 资源实例编号无效") from exc
    raise ValueError(f"{field} 资源实例编号无效")


def _add_interval(events, start, end):
    events[start] += 1
    events[end] -= 1


def _peak(events):
    current = peak = 0
    for time in sorted(events):
        current += events[time]
        peak = max(peak, current)
    return peak


def _ordered_disjoint(groups, field):
    for intervals in groups.values():
        intervals.sort(key=itemgetter(0))
        end = 0
        for start, next_end, *_, index in intervals:
            if start < end:
                raise ValueError(f"{field}[{index}] 区间重叠或重复")
            end = next_end


def inspect_leases(ops, locks, pools, human, until):
    """核对 [0, until) 内的作业与占用。无效记录抛出 ValueError。

    角色服务秒与占用秒按资源实例累加。人工作业按参与的人工实例
    计人秒。队列等待只记入动作汇总一次。主体汇总包括零人秒主体。
    """
    if type(until) is not int or until < 0:
        raise ValueError("until 必须为非负整数秒")
    if type(pools) is not dict or any(
        not _name(role) or "." in role or type(capacity) is not int or capacity < 0
        for role, capacity in pools.items()
    ):
        raise ValueError("pools 角色名称或容量无效")
    if type(human) not in (set, frozenset) or any(type(role) is not str or role not in pools for role in human):
        raise ValueError("human 必须是 pools 中的角色名集合")
    _array(ops, "ops")
    _array(locks, "locks")

    roles = {role: dict(capacity=capacity, serviceS=0, lockedS=0, lockedIdleS=0,
                        peakLocked=0, peakService=0, personS=0)
             for role, capacity in pools.items()}
    by_owner, by_op = {}, {}
    held_by_asset, work_by_owner = defaultdict(list), defaultdict(list)
    locked_events, service_events = defaultdict(Counter), defaultdict(Counter)
    required_service = set()

    for index, row in enumerate(locks):
        field = f"locks[{index}]"
        _array(row, field, 4)
        owner, asset, start, end = row
        if not _name(owner):
            raise ValueError(f"{field} 作业主体无效")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= until:
            raise ValueError(f"{field} 占用时间无效")
        role = _role(asset, pools, field)
        held_by_asset[asset].append((start, end, owner, index))
        by_owner.setdefault(owner, 0)
        roles[role]["lockedS"] += end - start
        _add_interval(locked_events[role], start, end)
        if role != "STAGE":
            required_service.add(index)

    _ordered_disjoint(held_by_asset, "locks")
    for index, row in enumerate(ops):
        field = f"ops[{index}]"
        _array(row, field, 6)
        owner, name, queued, start, end, assets = row
        if not _name(owner) or not _name(name):
            raise ValueError(f"{field} 作业主体或动作名称无效")
        if any(type(second) is not int for second in (queued, start, end)) or not 0 <= queued <= start < end <= until:
            raise ValueError(f"{field} 作业时间无效")
        _array(assets, f"{field}[5]")
        work_by_owner[owner].append((start, end, index))
        used = set()
        duration, person = end - start, 0
        for asset in assets:
            role = _role(asset, pools, field)
            if asset in used:
                raise ValueError(f"{field} 重复使用同一资源实例")
            used.add(asset)
            intervals = held_by_asset.get(asset, ())
            position = bisect_right(intervals, start, key=itemgetter(0)) - 1
            if position < 0 or intervals[position][1] < end or intervals[position][2] != owner:
                raise ValueError(f"{field} 作业缺少同主体资源占用覆盖")
            required_service.discard(intervals[position][3])
            roles[role]["serviceS"] += duration
            _add_interval(service_events[role], start, end)
            if role in human:
                person += duration
                roles[role]["personS"] += duration
        by_owner[owner] = by_owner.get(owner, 0) + person
        totals = by_op.setdefault(name, dict(operations=0, serviceS=0, queueS=0, personS=0))
        totals["operations"] += 1
        totals["serviceS"] += duration
        totals["queueS"] += start - queued
        totals["personS"] += person

    _ordered_disjoint(work_by_owner, "ops")
    if required_service:
        raise ValueError(f"locks[{min(required_service)}] 占用区间缺少同主体作业")
    for role, totals in roles.items():
        totals["lockedIdleS"] = totals["lockedS"] - totals["serviceS"]
        totals["peakLocked"] = _peak(locked_events[role])
        totals["peakService"] = _peak(service_events[role])
    return dict(roles=roles, byOwner=by_owner, byOp=by_op, personS=sum(by_owner.values()),
                opsN=len(ops), lockN=len(locks))
