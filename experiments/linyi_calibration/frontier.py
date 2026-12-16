"""独占整车全量覆盖的算术必要条件。仅返回聚合证据。"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from math import prod

from experiments.linyi_continuous.economics import GROSS_TARGET_FEN


_AXES = ("weightG", "volumeMm3", "floorMm2")
_REVENUE = ("netFreightFen", "freightFen")


@dataclass(frozen=True)
class _Truck:
    mm: tuple
    capacity: tuple
    cost: int


@dataclass(frozen=True)
class _Order:
    lane: str | int
    stop: str | int
    pieces: int
    revenue: tuple
    declared: tuple
    handled: tuple
    units: tuple


def _integer(value, field, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} 须为不小于 {minimum} 的整数")
    return value


def _dimensions(value, field):
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ValueError(f"{field} 须提供长宽高")
    return tuple(_integer(item, field) for item in value)


def _label(value, field):
    if isinstance(value, str) and value.strip() or type(value) is int and value > 0:
        return value
    raise ValueError(f"{field} 须为非空标识")


def _ceil(num, denom):
    return (num + denom - 1) // denom


def _fleet_options(fleet):
    models = defaultdict(list)
    for entry in fleet:
        if entry.get("source") not in ("CONTRACT", "HIRED"):
            continue
        model = _label(entry.get("model"), "fleet.model")
        mm = _dimensions(entry.get("mm"), "fleet.mm")
        length, width, _ = mm
        capacity = (_integer(entry.get("payload_g"), "fleet.payload_g"),
                    min(prod(mm), _integer(entry.get("limit_mm3"), "fleet.limit_mm3")),
                    length * width)
        models[str(model)].append(_Truck(mm, capacity, _integer(entry.get("cost_fen"), "fleet.cost_fen", 0)))
    if not models:
        raise ValueError("fleet 须包含至少一种合同或外调整车")
    return models


def _read_order(row):
    units = row.get("units")
    if not isinstance(units, (tuple, list)) or not units:
        raise ValueError("rows.units 须为非空装具列表")
    shape = tuple(_dimensions(unit.get("mm"), "rows.units.mm") for unit in units)
    declared = (_integer(row.get("weightG"), "rows.weightG"),
                _integer(row.get("declaredMm3"), "rows.declaredMm3"))
    handled = (sum(_integer(unit.get("grossG"), "rows.units.grossG") for unit in units),
               sum(prod(mm) for mm in shape),
               sum(length * width for length, width, _ in shape))
    return _Order(_label(row.get("lane"), "rows.lane"), _label(row.get("stop"), "rows.stop"),
                  _integer(row.get("pieces"), "rows.pieces"),
                  tuple(_integer(row.get(key), f"rows.{key}", 0) for key in _REVENUE),
                  declared, handled, shape)


def _group_orders(orders):
    by_stop, by_lane = defaultdict(list), defaultdict(list)
    for i, order in enumerate(orders):
        by_stop[order.lane, order.stop].append(i)
        by_lane[order.lane].append(i)
    return dict(byStop=list(by_stop.values()), byLane=list(by_lane.values()),
                network=[range(len(orders))] if orders else [])


def _fits_necessary(truck, demand, shape):
    if any(quantity > cap for quantity, cap in zip(demand, truck.capacity)):
        return False
    # 允许任意水平转向。窄边和对角线只是必要条件，门洞与进厢路径均放宽。
    length, width, height = truck.mm
    return all(h <= height and min(a, b) <= min(length, width)
               and max(a, b)**2 <= length**2 + width**2 for a, b, h in shape)


def _rate_floor(demand, rates):
    return max(_ceil(quantity * rate.numerator, rate.denominator)
               for quantity, rate in zip(demand, rates, strict=True))


def _option(orders, groups, trucks, declared):
    axes = _AXES[:2] if declared else _AXES
    demands = [order.declared if declared else order.handled for order in orders]
    maxima = tuple(max(truck.capacity[i] for truck in trucks) for i in range(len(axes)))
    cheapest = min(truck.cost for truck in trucks)
    rates = {}
    for premium in (0, GROSS_TARGET_FEN):
        rates[premium] = tuple(min(Fraction(truck.cost + premium, truck.capacity[i])
                                   for truck in trucks) for i in range(len(axes)))
    ticket_costs = [min((truck.cost for truck in trucks
                         if _fits_necessary(truck, demand, () if declared else order.units)), default=None)
                    for order, demand in zip(orders, demands, strict=True)]
    return {level: _summarize(orders, partitions, demands, axes, maxima, cheapest, rates, ticket_costs)
            for level, partitions in groups.items()}


def _summarize(orders, groups, demands, axes, maxima, cheapest, rates, ticket_costs):
    bounds = Counter()
    demand_totals = Counter(dict.fromkeys(axes, 0))
    axis_floors = Counter(dict.fromkeys(axes, 0))
    exclusive_floors = Counter(dict.fromkeys(axes, 0))
    accounts = {key: Counter(revenueFen=0, groupsFailingWithoutCost=0, groupsFailingWithScenarioCost=0,
                             minimumRevenueShortfallWithoutCostFen=0,
                             minimumRevenueShortfallWithScenarioCostFen=0) for key in _REVENUE}
    for group in groups:
        demand = [sum(demands[j][i] for j in group) for i in range(len(axes))]
        by_axis = [_ceil(quantity, cap) for quantity, cap in zip(demand, maxima, strict=True)]
        # 同轴超过最大单车容量一半的两票不可能共车。不同轴的票数不可相加。
        exclusive = [sum(2 * demands[j][i] > cap for j in group) for i, cap in enumerate(maxima)]
        count = max(*by_axis, *exclusive)
        ticket_cost_floor = max((ticket_costs[j] or 0 for j in group), default=0)
        cost = max(count * cheapest, _rate_floor(demand, rates[0]), ticket_cost_floor)
        no_cost = count * GROSS_TARGET_FEN
        with_cost = max(no_cost + cost, _rate_floor(demand, rates[GROSS_TARGET_FEN]))

        demand_totals.update(dict(zip(axes, demand, strict=True)))
        axis_floors.update(dict(zip(axes, by_axis, strict=True)))
        exclusive_floors.update(dict(zip(axes, exclusive, strict=True)))
        bounds.update(minimumVehicles=count, minimumCostFen=cost, minimumRevenueWithoutCostFen=no_cost,
                      minimumRevenueWithScenarioCostFen=with_cost)
        for i, key in enumerate(_REVENUE):
            revenue = sum(orders[j].revenue[i] for j in group)
            accounts[key].update(revenueFen=revenue, groupsFailingWithoutCost=int(revenue < no_cost),
                                 groupsFailingWithScenarioCost=int(revenue < with_cost),
                                 minimumRevenueShortfallWithoutCostFen=max(0, no_cost - revenue),
                                 minimumRevenueShortfallWithScenarioCostFen=max(0, with_cost - revenue))

    oversized = [order for order, ticket_cost in zip(orders, ticket_costs, strict=True) if ticket_cost is None]
    total_pieces = sum(order.pieces for order in orders)
    oversized_pieces = sum(order.pieces for order in oversized)
    for account in accounts.values():
        account["pooledRevenueShortfallWithoutCostFen"] = max(0, bounds["minimumRevenueWithoutCostFen"] - account["revenueFen"])
        account["pooledRevenueShortfallWithScenarioCostFen"] = max(0, bounds["minimumRevenueWithScenarioCostFen"] - account["revenueFen"])
        account["withoutCostStatus"] = _status(oversized or account["groupsFailingWithoutCost"])
        account["withScenarioCostStatus"] = _status(oversized or account["groupsFailingWithScenarioCost"])

    return dict(groupCount=len(groups), demand=dict(demand_totals),
                minimumVehiclesByCapacity=dict(axis_floors), minimumVehiclesByMutualExclusion=dict(exclusive_floors),
                minimumVehicles=bounds["minimumVehicles"], minimumCostFen=bounds["minimumCostFen"],
                minimumRevenueWithoutCostFen=bounds["minimumRevenueWithoutCostFen"],
                minimumRevenueWithScenarioCostFen=bounds["minimumRevenueWithScenarioCostFen"],
                oversizedOrders=len(oversized), oversizedPieces=oversized_pieces,
                maxServiceableOrders=len(orders) - len(oversized), maxServiceablePieces=total_pieces - oversized_pieces,
                capacityStatus=_status(oversized), revenueModes={key: dict(value) for key, value in accounts.items()})


def _status(fails):
    return "INFEASIBLE" if fails else "NOT_RULED_OUT"


def bound(rows, fleet):
    """输入全部票及连续经营车型模板，返回独占整车的 JSON 可序列化汇总。"""
    orders = [_read_order(row) for row in rows]
    models = _fleet_options(fleet)
    groups = _group_orders(orders)
    all_trucks = [truck for trucks in models.values() for truck in trucks]
    scenarios = {}
    for scenario, declared in (("handlingUnits", False), ("declaredOnly", True)):
        singles = {model: _option(orders, groups, trucks, declared) for model, trucks in models.items()}
        mixed = _option(orders, groups, all_trucks, declared)
        scenarios[scenario] = {level: dict(singleVehicleTypes={model: result[level] for model, result in singles.items()},
                                           mixedFleet=mixed[level]) for level in groups}
    return dict(model="EXCLUSIVE_TRUCK_NECESSARY_BOUNDS", orderCount=len(orders),
                pieceCount=sum(order.pieces for order in orders), grossMarginTargetFen=GROSS_TARGET_FEN,
                assumptions=dict(fleet="整车合同及外调车辆均可不限次使用。每次整车费取情景报价，其他费用放宽为零。",
                                 service="每票全部送达且票内同车。忽略时钟、车源周转、月台、门洞、进厢路径及装载细节。",
                                 byStop="同一线路同一目的点内合车。", byLane="同一线路内合车。",
                                 network="所有票可跨流向合车。",
                                 handlingUnits="按外廓和含具重量，装具单层落地且竖向固定，按整块矩形外廓计。",
                                 declaredOnly="假定申报重量体积为运输需求，放宽装具膨胀、占地及尺寸限制。",
                                 revenue="净运费和合计运费各自作为代理收入。逐车达到毛利目标要求各组收入覆盖组内全部目标和费用。",
                                 interpretation="未被排除仅表示本算术检验未证明不可行。情景车费和代理收入不代表实际成本或利润。"),
                scenarios=scenarios)
