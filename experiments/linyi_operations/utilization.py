"""用原生事件重算 LY-OPS-1.0 作业和成本口径，返回匿名汇总。"""

from collections import Counter, defaultdict
import json
from pathlib import Path


_HOURS_72 = 72 * 3600
_MOVES = ("UNLOAD", "FEEDIN", "PUT", "REJOIN", "HANDOFF")
_EXTRA = (*_MOVES, "EXAM", "REPACK", "PARTITION", "BEAM")
_OPERATIONS = frozenset(_EXTRA) | frozenset((
    "SCAN", "REVIEW", "ADMIT", "DWS", "FEED", "CELL", "SUPPLY", "ISSUE", "ASSEMBLE",
    "RECYCLE", "FILM", "RELEASE", "CART", "TRANSFER", "RETURN", "FORM_SETUP", "FORM_PICK",
    "FORM_FIX", "FORM_TRANSFER", "BOOK", "INBOUND", "CHECKIN", "BACK", "PREPARE", "POSITION",
    "PRESENT", "FORM_PRESENT", "LOAD", "FORM_LOAD", "SECURE", "EXIT",
))
_OWNER_KINDS = ("TICKET", "UNIT", "TRIP")
_DISPOSITIONS = ("SHIPPED", "HELD", "PENDING")


def _need(valid, field):
    if not valid:
        raise ValueError(field)


def _nonnegative(value):
    return type(value) is int and value >= 0


def _role(asset, capacities):
    role, _, index = asset.partition(".")
    _need(role in capacities and index.isascii() and index.isdecimal()
          and index == str(int(index)) and 1 <= int(index) <= capacities[role], "资源实例编号无效")
    return role


def _owners(tickets, result):
    orders = {row["id"]: row for row in result["orders"]}
    _need(len(orders) == len(result["orders"]) == len(tickets)
          and orders.keys() == {row["id"] for row in tickets}, "票级作业主体与输入不一致")
    owners = {key: ("TICKET", row) for key, row in orders.items()}
    for ticket in tickets:
        order = orders[ticket["id"]]
        if order["kind"] == "HOLD":
            continue
        for unit in ticket["units"]:
            _need(unit["id"] not in owners, "装载单元作业主体重复")
            owners[unit["id"]] = ("UNIT", order)
    for trip in result["trips"]:
        _need(trip["id"] not in owners, "车辆作业主体重复")
        owners[trip["id"]] = ("TRIP", trip)
    return owners


def _disposition(row, cut):
    if row.get("exit") is not None and row["exit"] <= cut:
        return "SHIPPED"
    if row.get("handed") is not None and row["handed"] <= cut:
        return "HELD"
    if (row.get("hold") is not None and row["hold"] <= cut
            and (row.get("zoneOut") is None or row["zoneOut"] > cut)):
        return "HELD"
    return "PENDING"


def _peak(events):
    current = highest = 0
    for time in sorted(events):
        current += events[time]
        highest = max(current, highest)
    return highest


def _count_interval(events, start, end):
    events[start] += 1
    events[end] -= 1


def _operation_totals():
    return dict(operations=0, completed=0, serviceS=0, queueS=0, personS=0)


def _add_operations(names, by_operation):
    total = Counter(_operation_totals())
    for name in names:
        total.update(by_operation.get(name, {}))
    return dict(total)


def _labor_summary(person_by_owner, owners, people, cut, fen_per_second):
    seconds = {state: {kind: Counter(dict.fromkeys(people, 0)) for kind in _OWNER_KINDS}
               for state in _DISPOSITIONS}
    unique = Counter()
    for owner, role_seconds in person_by_owner.items():
        kind, row = owners[owner]
        state = _disposition(row, cut)
        seconds[state][kind].update(role_seconds)
        unique[state, kind] += 1

    by_disposition = {}
    for state, breakdown in seconds.items():
        by_owner = {}
        by_role = Counter(dict.fromkeys(people, 0))
        for kind, role_seconds in breakdown.items():
            total = sum(role_seconds.values())
            by_owner[kind] = dict(owners=unique[state, kind], personS=total,
                                  illustrationFen=total * fen_per_second, byRole=dict(role_seconds))
            by_role.update(role_seconds)
        total = sum(by_role.values())
        by_disposition[state] = dict(personS=total, illustrationFen=total * fen_per_second,
                                     byRole=dict(by_role), byOwner=by_owner)
    total = sum(row["personS"] for row in by_disposition.values())
    return dict(personS=total, illustrationFen=total * fen_per_second, byDisposition=by_disposition)


def _window(cut, capacities, people, ops, locks, owners, fen_per_second):
    by_role = {role: dict(capacity=count, capacityS=count * cut, human=role in people,
                          serviceS=0, lockedS=0, queueS=0) for role, count in capacities.items()}
    by_operation = defaultdict(_operation_totals)
    service_events, lock_events = defaultdict(Counter), defaultdict(Counter)
    person_by_owner = defaultdict(Counter)
    for owner, name, queue, start, end, roles in ops:
        right = min(cut, end)
        service = max(0, right - start)
        waiting = max(0, min(cut, start) - queue)
        if not (service or waiting):
            continue
        row = by_operation[name]
        row["operations"] += int(service > 0)
        row["completed"] += int(end <= cut)
        row["serviceS"] += service
        row["queueS"] += waiting
        for role in roles:
            by_role[role]["queueS"] += waiting
            if service:
                by_role[role]["serviceS"] += service
                _count_interval(service_events[role], start, right)
                if role in people:
                    row["personS"] += service
                    person_by_owner[owner][role] += service
    for role, start, end, queued in locks:
        right = min(cut, end)
        if start < right:
            by_role[role]["lockedS"] += right - start
            _count_interval(lock_events[role], start, right)
        if queued is not None:
            by_role[role]["queueS"] += max(0, min(cut, start) - queued)

    for role, row in by_role.items():
        service, locked, capacity = (row[k] for k in ("serviceS", "lockedS", "capacityS"))
        peak_service = _peak(service_events[role])
        peak_locked = _peak(lock_events[role])
        _need(0 <= service <= locked <= capacity and peak_service <= peak_locked <= row["capacity"],
              "资源服务、占锁或并发超过容量")
        row.update(lockedIdleS=locked - service, freeS=capacity - locked,
                   peakService=peak_service, peakLocked=peak_locked,
                   serviceShare=service / capacity if capacity else None,
                   lockedShare=locked / capacity if capacity else None,
                   personS=service if role in people else 0)

    labor = _labor_summary(person_by_owner, owners, people, cut, fen_per_second)
    _need(labor["personS"] == sum(row["personS"] for row in by_role.values()) ==
          sum(row["personS"] for row in by_operation.values()), "人工分摊与服务人秒不一致")
    handling = dict(moves=_add_operations(_MOVES, by_operation),
                    byOperation={name: by_operation.get(name, _operation_totals()) for name in _EXTRA})
    return dict(fromS=0, toS=cut, byRole=by_role, byOperation=dict(sorted(by_operation.items())),
                labor=labor, handling=handling)


def _latest(rows, field):
    values = [row[field] for row in rows if row.get(field) is not None]
    _need(all(_nonnegative(value) for value in values), "业务终点时间无效")
    return max(values, default=None)


def summarize(payload, sc, result):
    """区间左闭右开，截面状态计入截面秒完成的业务事件。

    工序等待按参与资源分角色归集，不能跨角色相加。暂存位等待按
    共同受载具库存和暂存额度约束的整票排队乘以单元数计算。
    单元工时归入所属票的截面状态，整车工时留在车级。留置含已完成
    异常责任移交的票。人工金额示例按服务人秒折算。
    """
    design = json.loads(Path(__file__).with_name("design.json").read_text(encoding="utf-8"))
    hourly_fen = design["money"]["laborIllustrationFenH"]
    _need(type(hourly_fen) is int and hourly_fen > 0 and hourly_fen % 3600 == 0, "人工工时示例费率无效")
    fen_per_second = hourly_fen // 3600
    base = sc["id"] == "BASE"
    flow = design["flow"] if base else payload["design"]["flow"]
    capacities = dict(payload["params"]["pools"], REVIEW=sc["review"])
    if not base:
        capacities.update(flow["pools"])
    _need(all(_nonnegative(value) and value > 0 for value in capacities.values()), "资源容量无效")
    people = tuple(role for role in flow["people"] if role in capacities)
    tickets = payload["tickets"] if base else payload["variants"][sc["branch"]]
    owners = _owners(tickets, result)

    ops = []
    for owner, operation, queued, start, end, assets in result["ops"]:
        _need(owner in owners and operation in _OPERATIONS, "作业主体或工序无效")
        _need(all(_nonnegative(t) for t in (queued, start, end)) and queued <= start < end, "作业时钟无效")
        roles = tuple(_role(asset, capacities) for asset in assets)
        _need(len(set(roles)) == len(roles), "单项作业重复使用同类资源")
        ops.append((owner, operation, queued, start, end, roles))

    locks = []
    for owner, asset, start, end in result["locks"]:
        _need(owner in owners and all(_nonnegative(t) for t in (start, end)) and start < end, "锁定记录无效")
        role = _role(asset, capacities)
        queued = None
        if role == "STAGE":
            kind, order = owners[owner]
            queued = order["decision" if base else "queueAt"]
            _need(kind == "UNIT" and _nonnegative(queued) and queued <= start == order["reserved"],
                  "暂存位整票排队或预留时钟无效")
        locks.append((role, start, end, queued))

    orders = result["orders"]
    last_order, last_trip = _latest(orders, "exit"), _latest(result["trips"], "exit")
    end_points = dict(
        lastNormalExitS=max((t for t in (last_order, last_trip) if t is not None), default=None),
        lastHoldS=_latest(orders, "hold"),
        lastHandoffS=_latest(orders, "handed"),
        lastServiceEndS=max((end for _, _, _, _, end, roles in ops if roles), default=None),
    )
    full = max((t for t in end_points.values() if t is not None), default=0)
    payments = dict.fromkeys(("actualPayrollFen", "actualIdleLaborFen", "actualEquipmentFen",
                              "actualEnergyFen", "actualConsumablesFen", "actualStorageFen",
                              "actualExtraHandlingFen", "actualHandoffFen", "actualVehicleQuoteFen",
                              "actualVehicleWaitingFen", "actualPenaltyFen", "reportedMarginFen"))
    return dict(
        fixed72h=_window(_HOURS_72, capacities, people, ops, locks, owners, fen_per_second),
        fullOperations=_window(full, capacities, people, ops, locks, owners, fen_per_second),
        effectiveEndComponents=end_points, laborIllustrationFenPerHour=hourly_fen, payments=payments,
        queueBasis=dict(
            byOperation="单项作业从就绪至开始的等待，按工序计一次。",
            byRole="工序等待归入该工序的各参与角色，各角色排队秒存在共同部分。",
            stage="整票从进入预留队列至取得暂存位的等待按单元记，受暂存位和载具库存共同限制。",
        ),
    )
