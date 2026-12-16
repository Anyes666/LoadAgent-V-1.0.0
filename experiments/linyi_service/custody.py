"""LY-SVC-1.0 截面复核。读取内存账本，仅返回可公开的聚合计数和秒数。"""

from .lease_check import inspect_leases


DAY = 86400
_NATIVE_DEADLINE = 2 * DAY
_NATIVE_COLUMNS = (
    "cutS", "normallyExited", "arrivedNotNormallyExited",
    "arrivalClockOverdueIncludingAgingAfterHandoff", "externalHandoff",
    "outsideAwaitingAdmission", "scanStarted", "scanClockNormallyExitedOverdue",
    "scanClockPendingOverdue", "staged",
)
_CUSTODY_STATES = ("notArrived", "outsideAwaitingAdmission", "insidePending",
                   "externalHandoff", "normallyExited")
_CLOCK_STATES = ("pending", "normallyExited", "externalHandoff")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _validate_orders(orders, last):
    seen = set()
    for order in orders:
        key = order["id"]
        _require(type(key) is str and bool(key) and key not in seen, "订单标识缺失或重复")
        seen.add(key)
        arrival, admission, scan = (order[k] for k in ("scan", "inAt", "scanStart"))
        handoff, exit_, reserved, floor_out = (order[k] for k in ("handed", "exit", "reserved", "floorOut"))
        _require(all(type(t) is int for t in (arrival, admission, scan))
                 and 0 <= arrival <= admission <= scan <= last, "到场、入仓或扫描时序无效")
        if handoff is None:
            _require(all(type(t) is int for t in (reserved, floor_out, exit_))
                     and scan <= reserved <= floor_out <= exit_ <= last, "正常离场或备货时序无效")
        else:
            _require(type(handoff) is int and scan <= handoff <= last
                     and exit_ is reserved is floor_out is None, "外部移交时序或归属无效")


def _snapshot(orders, cut, deadline):
    counts = dict.fromkeys(_CUSTODY_STATES, 0)
    clocks = {label: dict(denominator=dict.fromkeys(_CLOCK_STATES, 0),
                          overdue=dict.fromkeys(_CLOCK_STATES, 0))
              for label in ("estimatedArrival", "simulatedScanStart")}
    staged = native_arrival_overdue = native_scan_shipped_overdue = native_scan_pending_overdue = 0
    for order in orders:
        arrival = order["scan"]
        if arrival > cut:
            counts["notArrived"] += 1
            continue

        exit_, handoff = order["exit"], order["handed"]
        if exit_ is not None and exit_ <= cut:
            state, clock_state, end = "normallyExited", "normallyExited", exit_
        elif handoff is not None and handoff <= cut:
            state, clock_state, end = "externalHandoff", "externalHandoff", handoff
        else:
            state = "insidePending" if order["inAt"] <= cut else "outsideAwaitingAdmission"
            clock_state, end = "pending", cut
        counts[state] += 1
        if order["reserved"] is not None:
            staged += order["reserved"] <= cut < order["floorOut"]

        scan = order["scanStart"]
        # native 在外部移交后仍沿估计到场钟计龄，截面保持冻结的 48 h 阈值。
        native_arrival_overdue += (end if state == "normallyExited" else cut) - arrival > _NATIVE_DEADLINE
        native_scan_shipped_overdue += state == "normallyExited" and end - scan > _NATIVE_DEADLINE
        native_scan_pending_overdue += clock_state == "pending" and cut - scan > _NATIVE_DEADLINE
        for label, start in (("estimatedArrival", arrival), ("simulatedScanStart", scan)):
            if start <= cut:
                clocks[label]["denominator"][clock_state] += 1
                clocks[label]["overdue"][clock_state] += end - start > deadline

    cohort = len(orders)
    pending = counts["outsideAwaitingAdmission"] + counts["insidePending"]
    exit_, handoff = counts["normallyExited"], counts["externalHandoff"]
    arrived = cohort - counts["notArrived"]
    _require(arrived == pending + exit_ + handoff, "截面互斥分母不平")
    counts.update(arrived=arrived, admitted=arrived - counts["outsideAwaitingAdmission"],
                  pending=pending, staged=staged)
    for clock in clocks.values():
        clock["started"] = sum(clock["denominator"].values())
        clock["notStarted"] = cohort - clock["started"]
    arrival_clock = clocks["estimatedArrival"]
    scan_clock = clocks["simulatedScanStart"]
    _require(arrival_clock["denominator"] == dict(zip(_CLOCK_STATES, (pending, exit_, handoff)))
             and scan_clock["denominator"]["normallyExited"] == exit_
             and scan_clock["denominator"]["externalHandoff"] == handoff
             and scan_clock["started"] <= counts["admitted"], "截面时钟分母不平")
    counts["scanStarted"] = scan_clock["started"]

    # native 的第三列含已完成外部移交的票据。
    native = [cut, exit_, arrived - exit_, native_arrival_overdue, handoff,
              counts["outsideAwaitingAdmission"], counts["scanStarted"],
              native_scan_shipped_overdue, native_scan_pending_overdue, staged]
    return counts, clocks, native


def _work_at(ops, people, cut, roles):
    effective = dict.fromkeys(sorted(people | {"FORK"}), 0)
    for _, _, _, start, end, assets in ops:
        seconds = min(cut, end) - start
        if seconds <= 0:
            continue
        for asset in assets:
            role = asset.split(".", 1)[0]
            if role in effective:
                effective[role] += seconds
    direct = {r: effective[r] for r in sorted(people)}
    after = {r: roles[r]["personS"] - direct[r] for r in direct}
    return dict(directPersonSByRole=direct, directPersonS=sum(direct.values()),
                forkEffectiveS=effective["FORK"],
                fullRunMinusCut=dict(directPersonSByRole=after, directPersonS=sum(after.values()),
                                     forkEffectiveS=roles["FORK"]["serviceS"] - effective["FORK"]))


def analyze(arm, deadline=_NATIVE_DEADLINE):
    """复核一个已清场的 study.json arm。时间等于截止值时仍算准时。

    票据截面含截面当秒完成的事件。有效工时积分区间为 [0, cutS)。
    已完成移交的票据单列，计龄截止于移交完成。未启动的时钟不判超时。
    native 列按其冻结的 48 h 阈值逐列核对。源账不一致时抛出 ValueError，输入保持原样。
    """
    try:
        _require(type(deadline) is int and deadline >= 0, "超时阈值须为非负整数秒")
        orders, last, ops = arm["orders"], arm["last"], arm["ops"]
        day_cuts = {"24h": DAY, "48h": 2 * DAY, "72h": 3 * DAY}
        _require(type(last) is int and last >= 3 * DAY, "清场秒数早于最后原生截面")
        _validate_orders(orders, last)

        roles, people = arm["roles"], set(arm["people"])
        _require(len(people) == len(arm["people"]) and "FORK" in roles and "FORK" not in people,
                 "直接人工与叉车角色不符")
        pools = {r: values["capacity"] for r, values in roles.items()}
        full = inspect_leases(ops, arm["locks"], pools, people, last)["roles"]
        _require(all(full[r] == roles[r] and all(type(v) is int for v in roles[r].values())
                     for r in full), "arm.roles 全程复算不符")

        raw = arm["cuts"]
        _require(type(raw) is list and len(raw) == len(day_cuts), "原生截面数量不符")
        cuts = {}
        for label, cut in (*day_cuts.items(), ("last", last)):
            counts, clocks, native = _snapshot(orders, cut, deadline)
            row = next((row for row in raw if row[0] == cut), None)
            if label != "last" or row is not None:
                _require(row == native and all(type(v) is int for v in row), f"原生截面 {label} 复算不符")
            cuts[label] = dict(cutS=cut, counts=counts, clocks=clocks,
                               native=dict(zip(_NATIVE_COLUMNS, native)) if row is not None else None,
                               work=_work_at(ops, people, cut, full))
        _require([row[0] for row in raw] == list(day_cuts.values()), "原生截面顺序不符")
        _require(cuts["last"]["counts"]["pending"] == cuts["last"]["counts"]["notArrived"] == 0,
                 "清场时仍有未结票据")
        delta = cuts["last"]["work"]["fullRunMinusCut"]
        _require(not any(delta["directPersonSByRole"].values()) and delta["forkEffectiveS"] == 0,
                 "截断工时与全程角色账不平")
        return dict(ordersN=len(orders), deadlineS=deadline, nativeDeadlineS=_NATIVE_DEADLINE,
                    cuts=cuts, fullRunRolesVerified=True)
    except (AttributeError, IndexError, KeyError, TypeError):
        raise ValueError("输入账本字段缺失或类型错误") from None
