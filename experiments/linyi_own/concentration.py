"""LY-MODE 开发需求的本仓净运费上界。金额均为整数分，无外部收入。"""

import re
from collections import Counter, defaultdict

from experiments.linyi_modes.layout import eligible
from .bounds import TARGET_FEN, TIERS


DAYS = 30
DAY_S = 86_400
CONTRACT_MM = (4200, 6800, 9600, 13_000, 17_500)


def _sequence(value, field):
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{field} 须为序列")
    return value


def _integer(value, field, minimum=None, maximum=None):
    if type(value) is not int:
        raise ValueError(f"{field} 须为整数")
    if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
        raise ValueError(f"{field} 超出允许范围")
    return value


def _key(row, key, field, seen):
    value = row.get(key)
    if not isinstance(value, str) or not value.strip() or value != value.strip() or value in seen:
        raise ValueError(f"{field}.{key} 空白或重复")
    seen.add(value)
    return value


def _profiles(profiles):
    parsed = []
    seen = set()
    for i, row in enumerate(_sequence(profiles, "profiles")):
        field = f"profiles[{i}]"
        if not isinstance(row, dict):
            raise ValueError(f"{field} 须为字典")
        key = _key(row, "id", field, seen)
        stop = row.get("stop")
        if not isinstance(stop, str) or not re.fullmatch(r"L[0-9]{2}-P[0-9]{2}", stop) or row.get("lane") != stop[:3]:
            raise ValueError(f"{field} 的 stop 和 lane 映射无效")
        for name in ("solo", "requiresDeclaration", "hard"):
            if type(row.get(name)) is not bool:
                raise ValueError(f"{field}.{name} 须为布尔值")
        kind = row.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError(f"{field}.kind 为空")
        # 与 LY-CAL 的 pack.construct 分流规则一致。
        ordinary = row["solo"] and kind != "FORM"
        channel = "ISO" if row["hard"] else "STANDARD" if ordinary else "EXPERT"
        if row.get("channel") != channel:
            raise ValueError(f"{field}.channel 与分流规则不符")
        net = _integer(row.get("netFreightFen"), f"{field}.netFreightFen")
        tiers = tuple(t for t, ok in zip(TIERS, (eligible(row), channel == "STANDARD", channel != "ISO")) if ok)
        parsed.append((key, stop, row["lane"], max(0, net), tiers))
    if not parsed:
        raise ValueError("profiles 至少须有一份首日模板")
    return parsed


def _contract_fees(vehicles):
    if not isinstance(vehicles, dict):
        raise ValueError("vehicles 须为字典")
    fees = {}
    seen = set()
    for i, row in enumerate(_sequence(vehicles.get("templates"), "vehicles.templates")):
        field = f"vehicles.templates[{i}]"
        if not isinstance(row, dict):
            raise ValueError(f"{field} 须为字典")
        _key(row, "code", field, seen)
        source = row.get("source")
        if source not in ("CONTRACT", "HIRED", "SLOT"):
            raise ValueError(f"{field}.source 无效")
        if source != "CONTRACT":
            continue
        mm = _sequence(row.get("mm"), f"{field}.mm")
        if len(mm) != 3:
            raise ValueError(f"{field}.mm 须有三个尺寸")
        length, _, _ = [_integer(size, f"{field}.mm[{j}]", 1) for j, size in enumerate(mm)]
        if length in fees:
            raise ValueError(f"{field}.mm[0] 合同车型重复")
        fees[length] = _integer(row.get("cost_fen"), f"{field}.cost_fen", 1)
    if set(fees) != set(CONTRACT_MM):
        raise ValueError("vehicles.templates 须覆盖五种合同车长")
    return {str(length): fees[length] for length in CONTRACT_MM}


def _mapped_stream(items, stream, orders):
    stream = _sequence(stream, "stream")
    orders = _sequence(orders, "orders")
    if len(stream) != len(orders):
        raise ValueError("stream 与 orders 的行数不同")
    n = len(items)
    seen = Counter()
    order_ids = set()
    previous_arrival = 0
    for i, (pair, order) in enumerate(zip(stream, orders, strict=True)):
        field = f"stream[{i}]"
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not isinstance(order, dict):
            raise ValueError(f"{field} 或 orders[{i}] 的行结构无效")
        arrival = _integer(pair[0], f"{field}[0]", previous_arrival, DAYS * DAY_S - 1)
        index = _integer(pair[1], f"{field}[1]", 0, 2 * n - 1)
        day = arrival // DAY_S
        base, stop, lane, net, tiers = items[index % n]
        if (_integer(order.get("day"), f"orders[{i}].day") != day
                or _integer(order.get("arrival_s"), f"orders[{i}].arrival_s") != arrival
                or order.get("base") != base):
            raise ValueError(f"orders[{i}] 的 day、arrival_s 或 base 与 {field} 不符")
        if "id" in order:
            _key(order, "id", f"orders[{i}]", order_ids)
        first = seen[day, base] == 0
        if first != (index < n) or (day == 0 and not first):
            raise ValueError(f"{field} 的当日首份或副本索引无效")
        seen[day, base] += 1
        previous_arrival = arrival
        yield day, stop, lane, net, tiers, first

    if sum((0, item[0]) in seen for item in items) != n:
        raise ValueError("第 0 日须完整包含每个模板各一次")
    if order_ids and len(order_ids) != len(orders):
        raise ValueError("orders 的 id 须全部提供或全部省略")


def _groups(daily, groups, span):
    return [
        dict(startDay=day, endDay=day + span - 1, group=group,
             maxNetFreightFen=sum(daily.get((d, group), 0) for d in range(day, day + span)))
        for day in range(DAYS + 1 - span) for group in groups
    ]


def _summary(rows, fees):
    # 最高值并列时保留最早的起始日及字典序最前的组。
    best = max(rows, key=lambda row: row["maxNetFreightFen"])
    maximum = best["maxNetFreightFen"]
    contracts = {}
    for length, fee in fees.items():
        threshold = fee + TARGET_FEN
        contracts[length] = dict(feeFen=fee, thresholdFen=threshold,
                                 passingGroupCount=sum(row["maxNetFreightFen"] >= threshold for row in rows),
                                 gapFen=threshold - maximum)
    return dict(groupCount=len(rows), maxNetFreightFen=maximum, maxStartDay=best["startDay"],
                maxEndDay=best["endDay"], maxGroup=best["group"], contracts=contracts)


def analyze(profiles, stream, orders, vehicles):
    """按到货日比较各点位与同线合并的净运费正部之和。

    day=0 表示首日。firstDailyTemplate 每日至多取每模板首份。
    allCopies 使用每个实际传入的实例。正 gapFen 表示距门槛的缺口。
    """
    items = _profiles(profiles)
    fees = _contract_fees(vehicles)
    points = sorted({item[1] for item in items})
    lanes = sorted({item[2] for item in items})
    variants = ("firstDailyTemplate", "allCopies")
    daily = {variant: {tier: (defaultdict(int), defaultdict(int)) for tier in TIERS} for variant in variants}
    counts = {variant: [0] * DAYS for variant in variants}
    for day, stop, lane, net, tiers, first in _mapped_stream(items, stream, orders):
        for variant in (variants if first else variants[1:]):
            counts[variant][day] += 1
            for tier in tiers:
                by_point, by_lane = daily[variant][tier]
                by_point[day, stop] += net
                by_lane[day, lane] += net

    scenarios = {}
    private = {}
    for variant, slices in daily.items():
        scenarios[variant] = {}
        private[variant] = {}
        for tier, (by_point, by_lane) in slices.items():
            tables = dict(pointDay=_groups(by_point, points, 1), laneDay=_groups(by_lane, lanes, 1),
                          pointAdjacentDays=_groups(by_point, points, 2),
                          laneAdjacentDays=_groups(by_lane, lanes, 2))
            private[variant][tier] = tables
            scenarios[variant][tier] = {key: _summary(rows, fees) for key, rows in tables.items()}

    return dict(
        days=DAYS, dayBase=0, pointCount=len(points), laneCount=len(lanes), targetMarginFen=TARGET_FEN,
        inputCountsByDay=counts, scenarios=scenarios, private=private,
        limits=[
            "本仓收入上界为组内各票净运费正部相加。仅比较一辆合同车的车费加目标金额，其余成本假定非负。",
            "只有低于门槛才能排除该组达到金额条件。金额达标不代表可装、可发、合规或有利润。",
            "同线合并放宽为同线所有点位可用，相邻两天放宽为组内两个自然到货日可用。",
            "相邻到货日口径与扫描完成后48小时不同，扫描排队和跨三个到货日的情形需另核。",
        ],
    )
