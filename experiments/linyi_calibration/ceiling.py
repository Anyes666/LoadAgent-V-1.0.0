"""首日模板各用至多一次时，独占合同车的单车收入上界。只计算必要条件。"""

from collections import defaultdict
from fractions import Fraction
from math import prod
from typing import NamedTuple

from experiments.linyi_continuous.economics import GROSS_TARGET_FEN
from experiments.linyi_service.strip import END, GAP


_FEES = ("netFreightFen", "freightFen")
_AXES = ("grossG", "outerMm3", "paddedFloorMm2")


class _Demand(NamedTuple):
    envelope: tuple
    resources: tuple
    fees: tuple


def _int(value, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError("invalid integer for single-truck ceiling")
    return value


def _key(value):
    if isinstance(value, str) and value.strip() or type(value) is int and value > 0:
        return value
    raise ValueError("missing template, model or destination key")


def _demand(bill):
    if not bill["units"]:
        raise ValueError("missing handling units")
    dx = dy = dz = mass = cube = floor = 0
    for unit in bill["units"]:
        x, y, z = map(_int, unit["mm"])
        dx, dy, dz = max(dx, x), max(dy, y), max(dz, z + _int(unit["liftMm"]))
        mass += _int(unit["grossG"])
        cube += x * y * z
        # 在正 x、y 方向各加一次间隙。合规单层落位的扩展矩形内部仍互不相交。
        floor += (x + GAP) * (y + GAP)
    return _Demand((dx, dy, dz), (mass, cube, floor), tuple(_int(bill[k], 0) for k in _FEES))


def _limits(truck):
    length, width, height = map(_int, truck["mm"])
    door_w, door_h = map(_int, truck["door_mm"])
    if door_w > width or length <= 2 * END or door_w <= 2 * GAP:
        raise ValueError("invalid vehicle or door dimensions")
    x, y = length - 2 * END, door_w - 2 * GAP
    return ((x, y, min(height, door_h)),
            (_int(truck["payload_g"]), min(_int(truck["limit_mm3"]), prod(truck["mm"])),
             (x + GAP) * (y + GAP)))


def _fits(demand, envelope, capacities):
    return all(v <= lim for v, lim in zip(demand.envelope + demand.resources, envelope + capacities,
                                         strict=True))


def _fractional(items, capacity):
    """单轴按收入密度递减放宽到分数票。交换低密度份额至高密度只会增加收入。

    每票的全部装具合并计量。可行整票收入为整数分，故末项向下取整仍是上界。
    """
    total = 0
    for fee, used in sorted(items, key=lambda item: Fraction(*item), reverse=True):
        if used >= capacity:
            return total + capacity * fee // used
        capacity -= used
        total += fee
    return total


def _bounds(candidates, capacities, fee):
    limits = {"sum": sum(d.fees[fee] for d in candidates)}
    for i, axis in enumerate(_AXES):
        limits[axis] = _fractional(((d.fees[fee], d.resources[i]) for d in candidates), capacities[i])
    return limits


def _stats(upper, margins):
    ruled = sum(m < GROSS_TARGET_FEN for m in margins)
    return dict(maxUpperFen=max(upper, default=None), maxMarginUpperFen=max(margins, default=None),
                ruledOut=ruled, notRuledOut=len(margins) - ruled)


def _group_summary(groups, trucks):
    # 保留分组顺序用于跨车型做并集，严禁组合不同车型的最大收入和最低车费。
    models = {}
    by_fee = {k: [[] for _ in groups] for k in _FEES}
    for model, truck in trucks.items():
        envelope, capacities = _limits(truck)
        cost = _int(truck["cost_fen"], 0)
        eligible = [[d for d in group if _fits(d, envelope, capacities)] for group in groups]
        cell = models[model] = dict(costFen=cost, requiredRevenueFen=cost + GROSS_TARGET_FEN,
                                    eligibleOrders=sum(map(len, eligible)),
                                    capacities=dict(zip(_AXES, capacities, strict=True)))
        for index, key in enumerate(_FEES):
            bounds = [_bounds(group, capacities, index) for group in eligible]
            upper = [min(row.values()) for row in bounds]
            margins = [v - cost for v in upper]
            cell[key] = _stats(upper, margins)
            cell[key]["maxByBoundFen"] = {axis: max((b[axis] for b in bounds), default=None)
                                          for axis in ("sum", *_AXES)}
            for per_group, value in zip(by_fee[key], upper, strict=True):
                per_group.append((value, value - cost))
    any_model = {key: _stats([max(v for v, _ in row) for row in rows],
                             [max(m for _, m in row) for row in rows])
                 for key, rows in by_fee.items()}
    return dict(groupCount=len(groups), models=models, anyModel=any_model)


def audit(bills, fleet):
    """对各组分别判断有没有可能开出一车，结果不含票、站点或线路标识。"""
    trucks = {}
    for truck in fleet:
        if truck["source"] == "CONTRACT":
            model = str(_key(truck["model"]))
            if model in trucks:
                raise ValueError("duplicate CONTRACT model")
            trucks[model] = truck
    if not trucks:
        raise ValueError("missing CONTRACT model")

    seen, orders = set(), []
    for b in bills:
        ticket = _key(b["id"])
        if ticket in seen:
            raise ValueError("duplicate template")
        seen.add(ticket)
        if type(b["bulk"]) is not bool or type(b["solo"]) is not bool:
            raise ValueError("invalid eligibility flag")
        if b["bulk"] or b["solo"]:
            orders.append((b, _demand(b)))
    scenarios = {}
    for flag in ("bulk", "solo"):
        selected = [(b, d) for b, d in orders if b[flag]]
        scenario = scenarios[flag] = dict(orderCount=len(selected))
        for key in ("stop", "lane"):
            grouped = defaultdict(list)
            for b, demand in selected:
                grouped[_key(b[key])].append(demand)
            scenario[key] = _group_summary(list(grouped.values()), trucks)
    return dict(orderCount=len(seen), grossMarginTargetFen=GROSS_TARGET_FEN, scenarios=scenarios,
                assumptions=dict(
                    scope="每票模板至多一次、整票同车。bulk 与 solo 分开分析。stop 同点，lane 同线虚拟转运。",
                    geometry=f"单层不转向，端距 {END} mm，间隙 {GAP} mm，直进门洞含举升。地板各轴和各具长宽各增一次间隙。",
                    ceiling="各组各车型分别筛票，取合计收入及重、方、地板单轴分数票上界的最小值，再跨组取最大。",
                    margin="仅扣对应合同整车费。anyModel 按组取车型毛利上界最大值判定，等于目标时未排除。",
                    limits="忽略时序、车源、装载顺序、扫掠、质心和其他费用。未排除不代表可装、能发或实际盈利。"))
