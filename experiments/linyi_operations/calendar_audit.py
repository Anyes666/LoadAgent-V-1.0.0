"""LY-OPS-1.0 非 BASE 运输复核。仅回读已发生的整票领用，独立重建车单与供给日历。

不调度资源。仓内审计另行核对预留资格、齐货时刻、存位和设备占用及等待。
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from re import fullmatch

from .packing import MIXED, layout


WAVE_S, OFFERS = 7200, 6
REFERENCE = ((1350, 52), (2600, 58), (3850, 62), (5100, 68),
             (6350, 72), (7600, 76), (8850, 82))
TRUCK_OPS = {"BOOK", "INBOUND", "CHECKIN", "BACK", "PREPARE", "PARTITION", "BEAM", "POSITION",
             "PRESENT", "FORM_PRESENT", "LOAD", "FORM_LOAD", "SECURE", "EXIT"}


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _nat(x, low=0):
    return type(x) is int and x >= low


def _array(rows):
    _need(isinstance(rows, list), "运输明细应为数组")
    return rows


def _index(rows):
    index = {}
    for row in _array(rows):
        key = row["id"]
        _need(isinstance(key, str) and key and key not in index, "票号缺失或重复")
        index[key] = row
    return index


def _allocation(payload, sc, result, orders):
    source = _index(payload["tickets"])
    tickets = _index(payload["variants"][sc["branch"]])
    _need(tickets and list(source) == list(tickets) and tickets.keys() == orders.keys(), "票表不完整或错序")
    pending, owners = {}, set(tickets)
    for key, ticket in tickets.items():
        order, stop = orders[key], ticket["stop"]
        _need(isinstance(stop, str) and stop.strip() and stop == source[key]["stop"]
              and ticket["kind"] == order["kind"], "交接点或票类")
        if "stopLanes" in payload["params"]:
            _need(stop in payload["params"]["stopLanes"] and
                  payload["params"]["stopLanes"][stop] == ticket["lane"] == source[key]["lane"], "站点与线路不符")
        cargo = _array(ticket["units"])
        if ticket["kind"] == "HOLD":
            _need(not cargo and all(order[k] is None for k in ("trip", "reserved", "ready", "exit")),
                  "留置票进入运输")
            continue
        _need(ticket["kind"] in ("AUTO", "FORM") and cargo, "可运票类别或单元缺失")
        family = cargo[0]["carrier"]
        _need((family == "PALLET") == (ticket["kind"] == "AUTO"), "载具与作业类别不符")
        for i, unit in enumerate(cargo, 1):
            uid = unit["id"]
            _need(uid == f"{key}.{i}" and uid not in owners and unit["carrier"] == family,
                  "单元归属、序号或同票载具不符")
            owners.add(uid)
        _need(all(_nat(order[k]) for k in ("reserved", "ready", "exit"))
              and order["reserved"] < order["ready"] < order["exit"], "运输票时钟")
        pending[key] = (order["reserved"], family, -len(cargo))

    allocation, previous = [], 0
    for t, family, delta, balance, owner in _array(result["stock"]):
        _need(_nat(t, previous) and type(delta) is int and delta and _nat(balance), "载具领用时序")
        previous = t
        if delta < 0:
            _need(pending.pop(owner, None) == (t, family, delta), "领用票号、数量、载具或预约时点")
            allocation.append((t, tickets[owner]))
        else:
            _need(owner == "SUPPLY", "补库主体错误")
    _need(not pending, "缺整票领用记录")
    return allocation, owners


@dataclass
class _Manifest:
    close: int
    slot: int
    vehicle: str
    stop: str
    orders: list
    units: list
    plan: dict


def _calendar(payload, sc, allocation):
    fleet, vehicles = payload["design"]["fleet"], payload["vehicles"]
    pattern = fleet["pattern"] if sc["hetero"] else [fleet["base"]]
    _need(len(pattern) == (OFFERS if sc["hetero"] else 1), "车型日历长度")
    flags = dict(mix=sc["mix"], tier=sc["tier"])
    span = sc["closeS"]
    manifests, tails = [], {}
    cursor = skipped = expired = 0
    for reserved, ticket in allocation:
        close = (reserved // span + 1) * span
        stop, units = ticket["stop"], ticket["units"]
        family = units[0]["carrier"]
        group = (close, stop, "MIX" if sc["mix"] and family in MIXED else family)
        last = tails.get(group)
        if last is not None:
            combined = last.units + units
            plan = layout(combined, vehicles[last.vehicle], **flags)
            if plan is not None:
                last.orders.append(ticket["id"])
                last.units, last.plan = combined, plan
                continue

        first_slot = (close // WAVE_S - 1) * OFFERS
        expired += max(0, first_slot - cursor)
        cursor = max(cursor, first_slot)
        # 日历循环一周仍不可装时终止，不为该票拆车或另选规则。
        for slot in range(cursor, cursor + len(pattern)):
            name = pattern[slot % len(pattern)]
            plan = layout(units, vehicles[name], **flags)
            if plan is not None:
                break
        else:
            raise ValueError("首票在整个车型周期内均不能整票装入")
        skipped += slot - cursor
        cursor = slot + 1
        trip = _Manifest(close, slot, name, stop, [ticket["id"]], units, plan)
        manifests.append(trip)
        tails[group] = trip
    return manifests, skipped, expired


def _pallet_seconds(center):
    """整毫米轴心，末端斜率 4 秒/米。用有理数计算正值半秒向上取整。"""
    for (x, t), (right, end) in zip(REFERENCE, REFERENCE[1:]):
        if x <= center <= right:
            return t + ((center - x) * (end - t) + (right - x) // 2) // (right - x)
    x, t = REFERENCE[0] if center < REFERENCE[0][0] else REFERENCE[-1]
    return t + ((center - x) * 4 + 500) // 1000


def _steps(manifest, params, length):
    yield "BOOK", params["responseS"], ""
    yield "INBOUND", params["approachS"], ""
    yield "CHECKIN", params["checkS"], "GATE PARK"
    yield "BACK", params["backS"], "DOCK YARD PARK"
    yield "PREPARE", params["prepareS"], "DOCK"
    plan = manifest.plan
    for i, unit in enumerate(manifest.units, 1):
        upper = i in plan["decks"]
        if i in plan["dividers"]:
            yield "PARTITION", 75, "DOCK FORK INSPECTOR"
        if upper:
            yield "BEAM", 120, "DOCK FORK INSPECTOR"
        times = unit["times"]
        yield "POSITION", times["POSITION"], "DOCK FORK"
        if unit["carrier"] == "PALLET":
            center = plan["positions"][i - 1][1] + unit["mm"][0] // 2
            yield "PRESENT", times["PRESENT"], "DOCK FORK GANTRY"
            yield "LOAD", _pallet_seconds(center) + 16 * upper, "DOCK FORK"
        else:
            yield "FORM_PRESENT", times["FORM_PRESENT"], "DOCK FORK SHUTTLE"
            _need(_nat(times["FORM_LOAD"], 1), "专具装车基准时长")
            yield "FORM_LOAD", times["FORM_LOAD"] + ((length - 9600) * 4 + 500) // 1000, "DOCK FORK"
    yield "SECURE", params["secureS"], "DOCK INSPECTOR"
    yield "EXIT", params["exitS"], "DOCK YARD GATE"


def _operations(manifest, trip, ops, params, length):
    expected = list(_steps(manifest, params, length))
    _need(len(ops) == len(expected), "车辆作业数量")
    previous = trip["call"]
    for (_, step, queue, start, end, used), (name, seconds, roles) in zip(ops, expected):
        if name == "BACK":
            previous = max(previous, trip["ready"])
        _need(step == name, "车上工序缺失或顺序错误")
        _need(_nat(queue) and queue == previous and _nat(start, queue) and _nat(end, start + 1)
              and _nat(seconds, 1) and end - start == seconds, f"{name} 排队时点或服务时长")
        if name in ("BOOK", "INBOUND", "PREPARE", "LOAD", "FORM_LOAD"):
            _need(start == queue, f"{name} 无需新增资源却发生等待")
        assets = {}
        for device in _array(used):
            _need(fullmatch(r"[A-Z]+\.[1-9][0-9]*", device), "设备编号格式")
            role, number = device.split(".")
            _need(int(number) <= params["pools"][role] and role not in assets, "设备超界或角色重复")
            assets[role] = device
        _need(assets.keys() == set(roles.split()), f"{name} 资源角色错误")
        if "DOCK" in assets:
            _need(assets["DOCK"] == trip["bay"], "月台编号不一致")
        if name == "CHECKIN":
            park = assets["PARK"]
        elif name == "BACK":
            _need(assets["PARK"] == park, "停车位中途更换")
        elif name == "POSITION":
            fork = assets["FORK"]
        elif name in ("PRESENT", "FORM_PRESENT", "LOAD", "FORM_LOAD"):
            _need(assets["FORK"] == fork, "装车中途更换叉车")
        previous = end
    _need((trip["arrive"], trip["check"], trip["back"], trip["exit"]) ==
          (ops[1][4], ops[2][4], ops[3][3], ops[-1][4]), "车辆作业与时钟汇总不符")


def _trip(payload, orders, trip, manifest, ops, last):
    m, plan = manifest, manifest.plan
    _need(trip["orders"] == m.orders and trip["units"] == [u["id"] for u in m.units]
          and trip["stop"] == m.stop and trip["carrier"] == m.units[0]["carrier"], "整票同点组车与装车序")
    _need(all(_nat(trip[k]) for k in ("slot", "close", "call", "arrive", "check", "back", "ready", "exit"))
          and trip["exit"] <= last, "车次时钟范围")
    _need((trip["close"], trip["slot"], trip["call"], trip["vehicle"]) ==
          (m.close, m.slot, (m.slot // OFFERS + 1) * WAVE_S, m.vehicle), "关单、供给时刻或车型日历不符")
    _need(all(orders[k]["trip"] == trip["id"] and orders[k]["exit"] == trip["exit"] for k in m.orders)
          and trip["ready"] == max(orders[k]["ready"] for k in m.orders), "票车对应或齐货时刻")
    for field in ("grossG", "outerMm3", "lengthMm"):
        _need(_nat(trip[field], 1) and trip[field] == plan[field], "装车毛重、外廓体积或占地长度")
    for field in ("dividers", "decks"):
        _need(trip[field] == plan[field] and all(_nat(i, 1) for i in trip[field]), "隔板或独立层架序号")
    _need(trip["placements"] == plan["positions"] and all(
        _nat(x) and type(y) in (int, float) and _nat(z) for _, x, y, z in trip["placements"]), "装卸坐标")
    _operations(m, trip, ops, payload["params"], payload["vehicles"][m.vehicle]["mm"][0])


def verify(payload, sc, result):
    """复核一组非 BASE 运输结果，仅返回匿名汇总。契约不符时抛 ValueError。"""
    try:
        _need(sc["id"] != "BASE" and result["id"] == sc["id"] and result["release"] is False,
              "运输情景或放行标志")
        _need(_nat(sc["closeS"]) and (payload["params"]["waveS"], payload["params"]["offers"]) == (WAVE_S, OFFERS)
              and sc["closeS"] == WAVE_S * (2 if sc["id"] in ("FOUR", "JOIN") else 1)
              and all(type(sc[k]) is bool for k in ("hetero", "mix", "tier")), "运输日历参数")
        _need(_nat(result["last"]) and result["last"] <= payload["params"]["maxS"], "清场时钟")
        orders = _index(result["orders"])
        allocation, owners = _allocation(payload, sc, result, orders)
        manifests, skipped, expired = _calendar(payload, sc, allocation)
        trips = _array(result["trips"])
        ids = [f"T{i:04d}" for i in range(1, len(manifests) + 1)]
        _need([t["id"] for t in trips] == ids and owners.isdisjoint(ids), "开车顺序或车号")
        groups = defaultdict(list)
        for row in _array(result["ops"]):
            _need(len(_array(row)) == 6, "工序记录长度")
            if row[0] in owners:
                _need(row[1] not in TRUCK_OPS, "车辆作业主体错误")
            else:
                groups[row[0]].append(row)
        _need(groups.keys() == set(ids), "缺少车辆工序或未知主体")
        for trip, manifest in zip(trips, manifests):
            _trip(payload, orders, trip, manifest, groups[trip["id"]], result["last"])
        return dict(status="PASS", trips=len(trips), shipped=len(allocation),
                    units=sum(len(t.units) for t in manifests), skipped_slots=skipped, expired_slots=expired,
                    dividers=sum(len(t.plan["dividers"]) for t in manifests),
                    decks=sum(len(t.plan["decks"]) for t in manifests),
                    by_vehicle=dict(Counter(t.vehicle for t in manifests)))
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError):
        raise ValueError("运输契约字段缺失或数据类型不符") from None
