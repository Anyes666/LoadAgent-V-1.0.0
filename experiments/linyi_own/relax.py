"""同点闭 48 小时窗口的整车必要条件，不生成车单。"""
from itertools import groupby

from experiments.linyi_modes.layout import eligible
from .bounds import TARGET_FEN
from .concentration import DAY_S, _contract_fees, _integer
from .necessary import SCAN_S, WINDOW_S, _observations


# 每计价单位所含基础单位数，各档价格为元/吨、元/方或元/平方米。
RATES = {
    "weightG": (10**6, (100, 200, 300)),
    "volumeMm3": (10**9, (50, 100, 150)),
    "areaMm2": (10**6, (100, 200, 300)),
}
MODES = ("net", "unlimited", "floor")


def _vehicles(vehicles):
    fees = _contract_fees(vehicles)
    templates = {str(t["mm"][0]): t for t in vehicles["templates"] if t["source"] == "CONTRACT"}
    result = {}
    for length, fee in fees.items():
        t = templates[length]
        capacity = dict(weightG=_integer(t.get("payload_g"), "payload_g", 1),
                        volumeMm3=_integer(t.get("limit_mm3"), "limit_mm3", 1),
                        areaMm2=t["mm"][0] * t["mm"][1])
        result[length] = dict(feeFen=fee, thresholdFen=fee + TARGET_FEN, capacity=capacity)
    return result


def _amounts(facts, area):
    quantities = dict(weightG=facts.gross, volumeMm3=facts.cube, areaMm2=area)
    return (max(0, facts.net), *(
        max(0, facts.net * scale - 100 * price * quantities[dim])
        for dim, (scale, prices) in RATES.items() for price in prices
    ))


def _points(profiles, stream, events):
    daily, points = _observations(profiles, stream, events)
    # _observations 按 stream 行序填充每日每点的严格准入明细，包含副本。
    # 沿相同次序把装具底面积补入，直接使用已校验的扫描完成时刻和票级事实。
    daily_rows = {key: iter(rows) for key, rows in daily.items()}
    rows_by_stop = {stop: [] for stop in points}
    areas = [sum(u["mm"][0] * u["mm"][1] for u in p["units"]) if eligible(p) else None
             for p in profiles]
    amounts = [None] * len(profiles)
    for arrival, index in stream:
        base = index % len(profiles)
        if areas[base] is None:
            continue
        stop = profiles[base]["stop"]
        scan, facts = next(daily_rows[arrival // DAY_S, stop])
        if amounts[base] is None:
            amounts[base] = _amounts(facts, areas[base])
        rows_by_stop[stop].append((scan, amounts[base]))
    return rows_by_stop


def _capacity_terms(capacity):
    terms = []
    offset = 1  # 第 0 项累计净运费正部。
    for dim, (scale, prices) in RATES.items():
        terms.append(tuple((i, 100 * price * capacity[dim] + scale - 1, scale)
                           for i, price in enumerate(prices, offset)))
        offset += len(prices)
    return terms


def _bounds(amounts, terms):
    # 对任意装得下的整票集合 S，净运费 <= λ×容量 + Σ_全窗 max(0, r−λ×票量)。
    # 分子以整数累计，容量项的 scale−1 只在整窗合计后实现向上取整。
    weight, volume, area = [min((amounts[i] + fixed) // scale for i, fixed, scale in dimension)
                            for dimension in terms]
    net = amounts[0]
    unlimited = min(net, weight, volume)
    return net, unlimited, min(unlimited, area)


def _point(stop, rows, vehicles):
    rows.sort(key=lambda row: row[0])
    amounts = [0] * (1 + sum(len(prices) for _, prices in RATES.values()))
    stats = {length: dict(maxFen=dict.fromkeys(MODES, 0), passingWindowCount=dict.fromkeys(MODES, 0))
             for length in vehicles}
    left = windows = 0
    # 每窗右端可以选最后一票的扫描完成时刻。移窗保留原窗全部票，所有加项非负。
    for end, same_scan in groupby(rows, key=lambda row: row[0]):
        for _, values in same_scan:
            for i, value in enumerate(values):
                amounts[i] += value
        while rows[left][0] < end - WINDOW_S:
            for i, value in enumerate(rows[left][1]):
                amounts[i] -= value
            left += 1
        windows += 1
        for length, (threshold, terms) in vehicles.items():
            row = stats[length]
            for mode, upper in zip(MODES, _bounds(amounts, terms), strict=True):
                row["maxFen"][mode] = max(row["maxFen"][mode], upper)
                row["passingWindowCount"][mode] += upper >= threshold
    return dict(stop=stop, tickets=len(rows), windowCount=windows, byVehicle=stats)


def audit(profiles, stream, vehicles, events):
    """复用 necessary.audit 入参，返回匿名 summary 和逐点 private。"""
    contracts = _vehicles(vehicles)
    modeled = {key: (truck["thresholdFen"], _capacity_terms(truck["capacity"]))
               for key, truck in contracts.items()}
    points = [_point(stop, rows, modeled) for stop, rows in _points(profiles, stream, events).items()]
    for key, truck in contracts.items():
        rows = [point["byVehicle"][key] for point in points]
        truck["maxFen"] = {mode: max(r["maxFen"][mode] for r in rows) for mode in MODES}
        truck["passingWindowCount"] = {mode: sum(r["passingWindowCount"][mode] for r in rows)
                                       for mode in MODES}
        truck["passingStopCount"] = {mode: sum(r["passingWindowCount"][mode] > 0 for r in rows)
                                     for mode in MODES}
    summary = dict(windowS=WINDOW_S, scanDurationS=SCAN_S, targetMarginFen=TARGET_FEN,
                   stopCount=len(points), tickets=sum(p["tickets"] for p in points),
                   windowCount=sum(p["windowCount"] for p in points), byVehicle=contracts,
                   pricesYuanPerUnit={dim: list(prices) for dim, (_, prices) in RATES.items()},
                   baseUnitsPerPriceUnit={dim: scale for dim, (scale, _) in RATES.items()},
                   limits=[
                       "同点严格准入，包含全部副本。各点按不同扫描完成秒计闭 48 小时窗，窗口可重叠。",
                       "净运费正部为纯运费上界。不限层数口径加额定载重与名义容积，单层地板再加整车内长乘内宽。",
                       "整票按全部装具的总毛重、总体积和直立底面积计，可平面旋转。无过道和安全间隙扣减。",
                       "固定量纲价格，逐窗取各适用上界最小值，再跨窗取最大。达到车费加 3000 元代表尚未排除。",
                       "仅按已有扫描时钟事后累计，放宽备妥、装卸、空间排布和其他非负成本。",
                   ])
    return dict(summary=summary, private=dict(byStop=points))
