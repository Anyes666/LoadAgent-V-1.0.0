"""LY-SVC-1.0 整组覆盖的数量必要条件，金额用整数分。"""

from collections import defaultdict

from .strip import END, GAP


REVENUE_MODES = ("freightFen", "netFreightFen")
QUOTE_LEVELS = ("zero", "low", "mid", "high")


def _integer(value, field, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} 须为不小于 {minimum} 的整数")
    return value


def _dimensions(values, count, field):
    if not isinstance(values, (list, tuple)) or len(values) != count:
        raise ValueError(f"{field} 应有 {count} 个尺寸")
    return tuple(_integer(value, field) for value in values)


def _limits(vehicle):
    length, width, _ = _dimensions(vehicle.get("mm"), 3, "vehicle.mm")
    door_width, _ = _dimensions(vehicle.get("door_mm"), 2, "vehicle.door_mm")
    if door_width > width:
        raise ValueError("vehicle.door_mm 门宽应不超过厢宽")
    usable_length = _integer(length - 2 * END, "车厢有效长度")
    usable_width = _integer(door_width - 2 * GAP, "门洞有效宽度")
    return dict(floorMm2=usable_length * usable_width,
                payloadG=_integer(vehicle.get("payload_g"), "vehicle.payload_g"),
                volumeMm3=_integer(vehicle.get("limit_mm3"), "vehicle.limit_mm3"))


def _demand(rows, declared):
    if declared:
        return dict(payloadG=sum(_integer(bill.get("weightG"), "票面重量") for bill, _ in rows),
                    volumeMm3=sum(_integer(bill.get("declaredMm3"), "票面体积") for bill, _ in rows))
    area = weight = volume = 0
    for bill, _ in rows:
        for unit in bill["units"]:
            length, width, height = _dimensions(unit.get("mm"), 3, "搬运单元外廓")
            footprint = length * width
            area += footprint
            weight += _integer(unit.get("grossG"), "搬运单元含具重量")
            volume += footprint * height
    return dict(floorMm2=area, payloadG=weight, volumeMm3=volume)


def _account(revenue, minimum_vehicles, quotes, target):
    ceiling = revenue // minimum_vehicles - target
    checks = {}
    for level, quote in quotes.items():
        per_vehicle = target + quote
        affordable = revenue // per_vehicle
        checks[level] = dict(fundableVehiclesUpper=affordable,
                             minimumVehicleShortfall=max(0, minimum_vehicles - affordable),
                             minimumRevenueShortfallFen=max(0, minimum_vehicles * per_vehicle - revenue))
    return dict(revenueFen=revenue, maxUniformQuoteFen=ceiling if ceiling >= 0 else None,
                quotes=checks)


def _group_result(rows, limits, quotes, target, declared):
    demand = _demand(rows, declared)
    # 各轴容量不能互换，每轴向上取整后取最大值。
    by_constraint = {axis: (quantity + limits[axis] - 1) // limits[axis]
                     for axis, quantity in demand.items()}
    minimum_vehicles = max(by_constraint.values())
    modes = {field: _account(sum(fees[field] for _, fees in rows), minimum_vehicles, quotes, target)
             for field in REVENUE_MODES}
    return dict(bills=len(rows), demand=demand, minimumVehiclesByConstraint=by_constraint,
                minimumVehicles=minimum_vehicles, revenueModes=modes)


def _summarize(groups, quotes):
    modes = {}
    for field in REVENUE_MODES:
        accounts = [group["revenueModes"][field] for group in groups]
        ceilings = [account["maxUniformQuoteFen"] for account in accounts]
        checks = {}
        for level in quotes:
            cells = [account["quotes"][level] for account in accounts]
            failing = [group for group, cell in zip(groups, cells) if cell["minimumVehicleShortfall"]]
            checks[level] = dict(groupsFailingFullCoverage=len(failing),
                                 billsInFailingGroups=sum(group["bills"] for group in failing),
                                 minimumVehicleShortfall=sum(cell["minimumVehicleShortfall"] for cell in cells),
                                 minimumRevenueShortfallFen=sum(cell["minimumRevenueShortfallFen"] for cell in cells),
                                 fundableVehiclesUpperSum=sum(cell["fundableVehiclesUpper"] for cell in cells))
        modes[field] = dict(maxUniformQuoteFen=None if None in ceilings else min(ceilings, default=None),
                            quotes=checks)
    return dict(bills=sum(group["bills"] for group in groups), groups=len(groups),
                minimumVehicles=sum(group["minimumVehicles"] for group in groups), revenueModes=modes)


def quantity_bound(bills, keys, vehicle, quotes, *, separate=False, target=300000):
    """返回公开汇总和受控组明细。bills 为同一 cargo.version 分支的完整输入。

    `target` 必须为正整数分。可承担车数上界取本组代理收入除以单车目标加报价，
    组间缺口分别计入。组的报价上界为本组收入除以车数下界再扣目标，向下取整。
    任一组免费仍不足时，整口径统一报价上界为 None。空口径也无可报告上界。
    `billsInFailingGroups` 统计整组覆盖未过必要条件所涉票量。
    """
    _integer(target, "target")
    if type(separate) is not bool:
        raise ValueError("separate 须为布尔值")
    if quotes.keys() != set(QUOTE_LEVELS):
        raise ValueError("quotes 须提供 zero、low、mid、high 四档")
    quotes = {level: _integer(quotes[level], f"quotes.{level}", 0) for level in QUOTE_LEVELS}
    if quotes["zero"] != 0:
        raise ValueError("quotes.zero 须为 0")
    limits = _limits(vehicle)
    pools = defaultdict(list)
    seen = set()
    for bill in bills:
        key, stop = bill.get("id"), bill.get("stop")
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("研究票标识缺失或重复")
        if not isinstance(stop, str) or not stop.strip():
            raise ValueError("目的点标识缺失")
        side = bill.get("side") if separate else None
        if separate and side not in ("A", "B"):
            raise ValueError("货源组须为 A 或 B")
        if not isinstance(bill.get("units"), list):
            raise ValueError("units 须为搬运单元列表")
        fees = keys.get(key, {}).get("fees", {})
        revenue = {field: _integer(fees.get(field), f"fees.{field}", 0) for field in REVENUE_MODES}
        seen.add(key)
        pools[stop, side].append((bill, revenue))

    summary = dict(grouping="POINT_SIDE" if separate else "POINT", targetFen=target, quoteFen=quotes,
                   singleVehicleLimits=limits,
                   assumptions=dict(admitted="使用已有搬运单元的单层占地、含具重量及外廓体积。",
                                    allDeclared="纳入全部输入票的代理收入和申报重量体积。假定申报量为运输需求，放宽准入和外廓约束。",
                                    economic="放宽时间、资源、具间间距、人时、分摊、费率及双方贡献约束。收入限本组使用。",
                                    interpretation="通过仅表示数量必要条件未排除整组覆盖。涉及票数为未通过组的总票数，"
                                                   "单票盈利结果仍未知。"))
    controlled = []
    for scope in ("admitted", "allDeclared"):
        scope_groups = []
        for (stop, side), rows in sorted(pools.items()):
            declared = scope == "allDeclared"
            considered = rows if declared else [(bill, fees) for bill, fees in rows if bill["units"]]
            if considered:
                result = _group_result(considered, limits, quotes, target, declared)
                scope_groups.append(result)
                controlled.append(dict(result, scope=scope, stop=stop, side=side))
        summary[scope] = _summarize(scope_groups, quotes)
    return summary, controlled
