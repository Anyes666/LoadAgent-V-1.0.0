"""LY-SVC 账后必要条件。只核对既有位置和计算上界，不生成装车清单。"""
from collections import defaultdict
from math import prod

from . import relaxation
from .archive import check
from .relaxation import FIELDS, LEVELS
from .strip import END, GAP


def _positive(*values):
    return all(type(v) is int and v > 0 for v in values)


def _capacity(vehicle):
    length, width, height = vehicle["mm"]
    door, opening = vehicle["door_mm"]
    x, y = length - 2 * END, door - 2 * GAP
    check(_positive(x, y, width, opening, height, vehicle["payload_g"], vehicle["limit_mm3"])
          and width >= door and (width - door) % 2 == 0 and height == 3000, "车型或净空假设不符")
    return dict(netLengthMm=x, netWidthMm=y, heightMm=height, gapMm=GAP,
                expandedFloorMm2=(x + GAP) * (y + GAP), floorMm2=x * y,
                mixed=dict(grossG=vehicle["payload_g"], outerMm3=vehicle["limit_mm3"],
                           floorPrismMm3=x * y * height))


def _check_trip(trip, cargo, vehicle, capacity):
    # 左下角不变，两个正向边界各外扩一次。半开矩形允许在边界相接。
    length, width, height = vehicle["mm"]
    door, opening = vehicle["door_mm"]
    left = (width - door) // 2 + GAP
    rectangles = []
    check([u["id"] for u in cargo] == trip["units"] and len(cargo) == len(trip["placements"]),
          "车载单元或位置缺失")
    for unit, position in zip(cargo, trip["placements"], strict=True):
        key, x, y, z = position
        dx, dy, dz = unit["mm"]
        check(key == unit["id"] and all(type(v) is int for v in (x, y, z)) and z == 0
              and _positive(dx, dy, dz, unit["grossG"], unit["liftMm"]), "位置错位或单元分量错误")
        far, right = x + dx + GAP, y + dy + GAP
        check(END <= x and far <= length - END + GAP and left <= y and right <= width - left + GAP
              and dz + unit["liftMm"] <= min(height, opening), "边界或高度超限")
        check(all(far <= a or b <= x or right <= c or d <= y for a, b, c, d in rectangles),
              "外扩矩形相交")
        rectangles.append((x, far, y, right))
    area = sum((b - a) * (d - c) for a, b, c, d in rectangles)
    check(area <= capacity["expandedFloorMm2"]
          and sum(prod(u["mm"][:2]) for u in cargo) == trip["areaMm2"] <= capacity["floorMm2"]
          and sum(prod(u["mm"]) for u in cargo) == trip["outerMm3"] <= vehicle["limit_mm3"]
          and sum(u["grossG"] for u in cargo) == trip["grossG"] <= vehicle["payload_g"],
          "车载面积、体积或载重不符")
    return area


def _verify(arm, rows, vehicle, capacity):
    index = {r["id"]: r for r in rows}
    check(rows and len(index) == len(rows) and all(r == index[r["id"]] for r in
          relaxation.records(arm, index)), "票据映射或分量不符")
    orders = {o["id"]: o for o in arm["orders"]}
    units = arm["units"]
    loaded, used, trips = set(), set(), set()
    areas = []
    for trip in arm["trips"]:
        keys = trip["orders"]
        check(trip["id"] and trip["id"] not in trips and keys and len(keys) == len(set(keys))
              and loaded.isdisjoint(keys) and all(orders[k]["trip"] == trip["id"]
              and orders[k]["stop"] == trip["stop"] and orders[k]["unitIds"] for k in keys),
              "车次或整票归属不符")
        trips.add(trip["id"])
        loaded.update(keys)
        ids = [uid for k in keys for uid in orders[k]["unitIds"]]
        check(ids == trip["units"] and used.isdisjoint(ids) and len(ids) == len(set(ids)),
              "单元重复或次序不符")
        used.update(ids)
        areas.append(_check_trip(trip, [units[u] for u in ids], vehicle, capacity))
    check(used == units.keys() and loaded == {r["id"] for r in rows if r["shipped"]} and loaded,
          "发运票或单元覆盖不符")
    sent, mixed = [], []
    for row in rows:
        ids = orders[row["id"]]["unitIds"]
        check(row["shipped"] is bool(ids) and _positive(row["weightG"], row["declaredMm3"]),
              "票面分量或发运状态不符")
        if ids:
            area = sum((units[u]["mm"][0] + GAP) * (units[u]["mm"][1] + GAP) for u in ids)
            sent.append(dict(row, expandedMm2=area))
            mixed.append(dict(row, floorPrismMm3=row["areaMm2"] * capacity["heightMm"]))
        else:
            mixed.append(dict(row, grossG=row["weightG"], outerMm3=row["declaredMm3"],
                              floorPrismMm3=row["declaredMm3"]))
    check(sum(areas) == sum(r["expandedMm2"] for r in sent), "外扩面积不守恒")
    return sent, mixed, dict(trips=len(trips), units=len(used), sentBills=len(sent),
                             heldBills=len(rows) - len(sent), expandedMm2=sum(areas),
                             maxTripExpandedMm2=max(areas), sentAreaMm2=sum(r["areaMm2"] for r in sent),
                             heldDeclaredMm3=sum(r["declaredMm3"] for r in rows if not r["shipped"]))


def _bounds(pairs, floor, mid, target):
    """任一单车子集总面积 ≤ F。扣 K*a/F 后逐项截正，再加回至多 K 分。

    以两倍 K 运算以容纳半分。整车收入为整数分，先累加再向下取整。
    """
    density = max(floor * fee // area for fee, area in pairs)
    twice = dict(zero=0, target=2 * target, half=mid + target, mid=2 * mid, density=2 * density)
    result = {}
    for label, k in twice.items():
        surplus = sum(max(0, 2 * floor * fee - k * area) for fee, area in pairs)
        result[label] = dict(twiceKFen=k, twiceSurplusFenMm2=surplus,
                             upperFen=(k * floor + surplus) // (2 * floor))
    return result


def _single(groups, field, floor, mid, target):
    tests = [_bounds([(r["fees"][field], r["expandedMm2"]) for r in g], floor, mid, target)
             for g in groups]
    # 先在各组取最紧界，后跨组取最大。不得混合不同组的 K 与余项。
    best = [min(cell["upperFen"] for cell in test.values()) for test in tests]
    maxima = {k: max((g[k] for g in tests), key=lambda cell: (cell["upperFen"], cell["twiceKFen"]))
              for k in tests[0]}
    fail = [len(g) for g, upper in zip(groups, best) if upper < mid + target]
    return dict(groups=len(groups), bills=sum(map(len, groups)),
                revenueFen=sum(t["zero"]["upperFen"] for t in tests),
                highestGroupFen=maxima["zero"]["upperFen"], upperFen=max(best),
                midGapFen=max(0, mid + target - max(best)), groupsBelowMid=len(fail),
                billsBelowMid=sum(fail), bounds=maxima)


def _mixed(groups, field, capacity, mid, target):
    prices = dict(mid=mid)
    by_group = [relaxation.group(g, capacity, field, prices, target) for g in groups]
    summary = relaxation.summarize(by_group, prices, target)
    summary["axes"] = {k: sum(g["axes"][k] for g in by_group) for k in capacity}
    q = summary["quotes"]["mid"]
    q["wholeGroupBillsUpper"] = summary["bills"] - q["billsInShortGroups"]
    q["vehicleShortfall"] = sum(max(0, g["minimum"] - g["quotes"]["mid"]["fundableVehicles"])
                                for g in by_group)
    check(q["wholeGroupBillsUpper"] <= q["possibleBillsUpper"] <= summary["bills"]
          and q["sumGroupGapFen"] >= q["globalGapFen"], "混合口径覆盖或缺口矛盾")
    return summary


def _groups(rows, level):
    groups = defaultdict(list)
    for r in rows:
        groups[None if level == "pool" else r[level]].append(r)
    return list(groups.values())


def audit(arm, rows, vehicle, quotes, target=300000):
    """只返回无票号、车号、地点及线路标识的聚合结果。rows 来自 relaxation.records。"""
    try:
        mid = quotes["mid"]
        check(_positive(target) and type(mid) is int and mid >= 0, "目标或中价无效")
        capacity = _capacity(vehicle)
        sent, mixed, verified = _verify(arm, rows, vehicle, capacity)
    except (KeyError, TypeError, IndexError, AttributeError):
        raise ValueError("车辆、账册、位置或票据字段缺失或格式错误") from None
    verified["mixedDemand"] = {k: sum(r[k] for r in mixed) for k in capacity["mixed"]}
    single, all_bills = {}, {}
    for level in LEVELS:
        shipped, cohort = _groups(sent, level), _groups(mixed, level)
        single[level] = {f: _single(shipped, f, capacity["expandedFloorMm2"], mid, target) for f in FIELDS}
        all_bills[level] = {f: _mixed(cohort, f, capacity["mixed"], mid, target) for f in FIELDS}
    return dict(targetFen=target, midFen=mid, thresholdFen=mid + target, capacity=capacity,
                verified=verified, sent=single, mixed=all_bills,
                scope=dict(
                    sent="保留已发单元及单层双轴间距。每票面积为逐具外扩面积之和。"
                         "每组取五个收入上界之最小，再跨组取最大。各项单列跨组最大及该组的两倍K和余项分子。"
                         "density 的 K 为组内最大票面收入面积比乘外扩底面积后向下取整。",
                    mixed="已发用含具重量、外廓体积、原占地乘厢高。未发按申报重方、零载具、可用全高。"
                          "两者地面投影不重叠。各组逐轴向上取整后取最大车数下界，再跨组相加。",
                    coverage="中价加目标按车计。整组不足时仅排除整组覆盖。部分覆盖可借用本组所有收入，"
                             "各轴独立按最小用量累计计票，再取最小票数上界。跨组不调剂收入。",
                    limits="三项收入分别计算。放宽时序、准入、人时、分摊及双方贡献。"
                           "结果仅为必要条件，不能据此定价、认定可装、盈利或放行。"))
