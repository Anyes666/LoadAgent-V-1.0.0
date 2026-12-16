"""LY-OWN 同点事后必要条件。只累计金额与尺寸，不构造车单或时间表。"""
from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby
from math import prod

from experiments.linyi_modes.layout import END, GAP
from .bounds import TARGET_FEN, _fees
from .concentration import DAYS, DAY_S, _integer, _profiles, _sequence


WINDOW_S = 48 * 3600
SCAN_S = 8
LENGTH_MM = 17_500
CAPACITY_MM = LENGTH_MM - 2 * END
PRICES = (200, 300, 400)  # 元/米


@dataclass(frozen=True)
class _Facts:
    net: int
    weight: int
    pieces: int
    units: int
    gross: int
    cube: int
    span: int

    def amounts(self):
        # 用千分之一分精度累计，避免逐票舍入。
        return (max(0, self.net), *(max(0, 1000*self.net - 100*p*self.span) for p in PRICES))


def _facts(p):
    units = _sequence(p.get("units"), "units")
    gross = cube = span = 0
    for u in units:
        if not isinstance(u, dict) or len(_sequence(u.get("mm"), "mm")) != 3:
            raise ValueError("装具尺寸无效")
        sizes = [_integer(x, "mm", 1) for x in u["mm"]]
        gross += _integer(u.get("grossG"), "grossG", 1)
        cube += prod(sizes)
        span += sizes[0] + GAP
    weight = _integer(p.get("weightG"), "weightG", 1)
    if not units or gross < weight or p.get("packed") != [cube, gross, 1]:
        raise ValueError("整票装具与预约不一致")
    return _Facts(p["netFreightFen"], weight, _integer(p.get("pieces"), "pieces", 1),
                  len(units), gross, cube, span)


def _observations(profiles, stream, events):
    # 与相邻日收入核算共用输入规则，strict 唯一来源是 layout.eligible(p)。
    items = _profiles(profiles)
    n = len(items)
    facts = [_facts(p) if "strict" in item[4] else None
             for p, item in zip(profiles, items, strict=True)]
    if len(_sequence(stream, "stream")) != len(_sequence(events, "events")):
        raise ValueError("到货与事件行数不一致")
    daily = defaultdict(list)
    points = {k: [] for k in sorted({item[1] for item in items})}
    seen = set()
    previous = 0
    for i, (pair, event) in enumerate(zip(stream, events, strict=True)):
        if len(_sequence(pair, "stream row")) != 2 or len(_sequence(event, "event")) < 7:
            raise ValueError(f"第 {i} 行字段缺失")
        arrival = previous = _integer(pair[0], "arrival", previous, DAYS*DAY_S - 1)
        j = _integer(pair[1], "index", 0, 2*n - 1)
        day, base, first = arrival // DAY_S, j % n, j < n
        if first != ((day, base) not in seen) or (day == 0 and not first):
            raise ValueError(f"第 {i} 行首份/副本标记错误")
        seen.add((day, base))
        unload = _integer(event[5], "unloadStart", arrival)
        scan = _integer(event[6], "scanStart", unload) + SCAN_S
        _integer(event[0], "ready", scan)
        f = facts[base]
        if f is not None:
            stop = items[base][1]
            daily[day, stop].append((scan, f))
            points[stop].append((scan, first, f.amounts()))
    if any((0, j) not in seen for j in range(n)):
        raise ValueError("首日模板不完整")
    return daily, points


def _prices(amounts):
    # 对任意能单列放入的整票集合 S，Σ_S span <= 可用长 + 一个间隔。
    # Σ_S r <= λ(可用长 + 间隔) + Σ_全窗 max(0, r - λ span)，最后向上取整到分。
    return {str(p): (residual + 100*p*(CAPACITY_MM + GAP) + 999) // 1000
            for p, residual in zip(PRICES, amounts[1:], strict=True)}


def _exception(day, stop, rows, revenue, payload, volume):
    times, facts = zip(*rows)
    lo, hi = min(times), max(times)
    length = sum(f.span for f in facts) - GAP
    gross, cube = sum(f.gross for f in facts), sum(f.cube for f in facts)
    prices = _prices([sum(v) for v in zip(*(f.amounts() for f in facts), strict=True)])
    return dict(stop=stop, day0=day, day1=day+1, tickets=len(rows),
                pieces=sum(f.pieces for f in facts), units=sum(f.units for f in facts),
                netFreightFen=sum(f.net for f in facts), positiveNetFreightFen=revenue,
                weightG=sum(f.weight for f in facts), packedG=gross, packedMm3=cube,
                singleLaneMm=length, lengthExceeded=length > CAPACITY_MM,
                payloadExceeded=gross > payload, volumeExceeded=cube > volume,
                earliestScanEndS=lo, latestScanEndS=hi, earliestExitS=hi, latestExitS=lo+WINDOW_S,
                commonWindow=hi <= lo+WINDOW_S, byPriceFen=prices,
                fixedLaneFen=min(revenue, *prices.values()))


def _adjacent(daily, points, threshold, payload, volume):
    exceptions = []
    maximum = 0
    for day in range(DAYS-1):
        for stop in points:
            rows = daily.get((day, stop), []) + daily.get((day+1, stop), [])
            revenue = sum(max(0, f.net) for _, f in rows)
            maximum = max(maximum, revenue)
            if revenue >= threshold:
                exceptions.append(_exception(day, stop, rows, revenue, payload, volume))
    summary = dict(groupCount=(DAYS-1)*len(points), maxNetFreightFen=maximum,
                   passingGroupCount=len(exceptions),
                   commonWindowCount=sum(row["commonWindow"] for row in exceptions))
    return summary, exceptions


def _point(stop, rows, threshold):
    """任意非空闭窗左移至末次扫描作右端即可覆盖原票。各加项非负。"""
    prices = {str(p): 0 for p in PRICES}
    amounts = [0] * (1+len(PRICES))
    left = windows = maximum = fixed = passing = fixed_passing = 0
    for end, group in groupby(rows, key=lambda row: row[0]):
        for _, _, values in group:
            for i, value in enumerate(values):
                amounts[i] += value
        while rows[left][0] < end-WINDOW_S:
            for i, value in enumerate(rows[left][2]):
                amounts[i] -= value
            left += 1
        bounds = _prices(amounts)
        combined = min(amounts[0], *bounds.values())
        windows += 1
        passing += amounts[0] >= threshold
        fixed_passing += combined >= threshold
        maximum = max(maximum, amounts[0])
        fixed = max(fixed, combined)
        for p, bound in bounds.items():
            prices[p] = max(prices[p], bound)
    return dict(stop=stop, tickets=len(rows), windowCount=windows, passingWindowCount=passing,
                fixedLanePassingWindowCount=fixed_passing, maxNetFreightFen=maximum,
                maxByPriceFen=prices, maxFixedLaneFen=fixed)


def _summarize(rows, threshold):
    return dict(stopCount=len(rows), tickets=sum(r["tickets"] for r in rows),
                windowCount=sum(r["windowCount"] for r in rows),
                passingWindowCount=sum(r["passingWindowCount"] for r in rows),
                fixedLanePassingWindowCount=sum(r["fixedLanePassingWindowCount"] for r in rows),
                passingStopCount=sum(r["maxNetFreightFen"] >= threshold for r in rows),
                fixedLanePassingStopCount=sum(r["maxFixedLaneFen"] >= threshold for r in rows),
                maxNetFreightFen=max(r["maxNetFreightFen"] for r in rows),
                maxByPriceFen={str(p): max(r["maxByPriceFen"][str(p)] for r in rows) for p in PRICES},
                maxFixedLaneFen=max(r["maxFixedLaneFen"] for r in rows))


def audit(profiles, stream, vehicles, events):
    """events 按 stream 行序传入。汇总与含点位的私有明细分开返回。"""
    fee = _fees(vehicles).get(str(LENGTH_MM))
    if fee != 823_048 or TARGET_FEN != 300_000 or (END, GAP) != (150, 50):
        raise ValueError("17.5 m 合同车费、目标金额或单列间隙与登记不符")
    truck = next(t for t in vehicles["templates"]
                 if t["source"] == "CONTRACT" and t["mm"][0] == LENGTH_MM)
    payload = _integer(truck.get("payload_g"), "payload_g", 1)
    volume = _integer(truck.get("limit_mm3"), "limit_mm3", 1)
    threshold = fee + TARGET_FEN
    daily, points = _observations(profiles, stream, events)
    adjacent, exceptions = _adjacent(daily, points, threshold, payload, volume)
    scan = {"firstCopies": [], "allCopies": []}
    for stop, rows in points.items():
        rows.sort(key=lambda row: row[0])
        scan["firstCopies"].append(_point(stop, [row for row in rows if row[1]], threshold))
        scan["allCopies"].append(_point(stop, rows, threshold))
    summary = dict(
        days=DAYS, dayBase=0, feeFen=fee, targetMarginFen=TARGET_FEN, thresholdFen=threshold,
        lengthMm=LENGTH_MM, usableMm=CAPACITY_MM, gapMm=GAP, endMm=END,
        payloadG=payload, limitMm3=volume, windowS=WINDOW_S, scanDurationS=SCAN_S,
        pricesYuanPerM=list(PRICES), adjacentDays=adjacent,
        scan48h={k: _summarize(rows, threshold) for k, rows in scan.items()},
        limits=[
            "同点严格准入。相邻两到货日含全部副本，按净运费正部之和筛查，例外物量和共同离场区间计全组。",
            "按既有事件扫描完成秒事后核算。共同离场只取扫描后48小时闭区间交集，未计备妥与作业。",
            "firstCopies 取各到货日每模板首份，allCopies 含全部副本。每点按不同扫描完成秒计闭窗，可重叠。",
            "单列固定朝向。每票 span 为各装具长加间隔之和（毫米），λ 为元/米，r 为净运费分。",
            "各档上界为 Σmax(0,r−λ×span/10) + λ×(可用长+间隔)/10 分，合计向上取整，不选票。",
            "各窗先取三档与净运费正部之和的最小值，再跨窗取最大。只有上界低于门槛才可排除。",
            "限本仓同点、其他成本非负。未验证动态可行性，单列结论不外推到多列、转向或其他装法。",
        ])
    return dict(summary=summary, private=dict(adjacentExceptions=exceptions, scan48h=scan))
