"""截至研究日零时的车批登记口径、方向覆盖与固定服务成本分摊假设。"""
from collections import Counter
from fractions import Fraction
import json

from experiments.linyi_continuous import fleet
from experiments.linyi_warehouse import road


POINTS_HASH = "5eba2b5a7b52bc86a74b9fe2f4195317bca2171443a5ae9dee2c5590e062a30c"
TONNES_PER_M3 = Fraction(5, 16)
GOAL_FEN = 300_000
LOAD = ("装车重量", "装车体积", "装车件数", "总单数")
INCOME = ("总运费", "运费", "前端支出", "后端支出", "接货费支出", "平均吨价", "平均方价")
QUANTILES = ("q25", "q50", "q75")


def _pair(value):
    return [value.numerator, value.denominator]


def _quantiles(values):
    """等批权，零基秩 (n-1)p，原始精度插值。"""
    data = sorted(values)
    out = {}
    for i, key in enumerate(QUANTILES, 1):
        left, rest = divmod((len(data) - 1) * i, 4)
        value = data[left]
        if rest:
            value += (data[left + 1] - data[left]) * Fraction(rest, 4)
        out[key] = value
    return out


def _summary(values):
    data = [x for x in values if x is not None]
    if len(data) < 3:
        return dict(n=len(data), **dict.fromkeys(QUANTILES))
    return dict(n=len(data), **{k: int(v) if v == int(v) else float(v)
                                for k, v in _quantiles(data).items()})


def _money(value):
    if fleet._blank(value):
        return None
    cents = Fraction(str(value)) * 100
    if cents.denominator != 1:
        raise ValueError("登记金额无法精确到分")
    return int(cents)


def _read(spec, seen, points):
    old = spec["source"] == "F08"
    start, end = ("网点", "到站") if old else ("发车部门", "到达部门")
    fee = "运输费合计" if old else "车费合计"
    parts = (("现付运输费", "现付油卡费", "到付运输费", "回付运输费") if old else
             ("现付车费", "现付油卡费", "到付车费", "回付车费"))
    extra = ("实际运费",) if old else ("任务号", "车长", "车辆来源", *INCOME)
    fields = ("发车时间", "发车批次", start, end, "车辆线路", *LOAD, fee, *parts, "单车毛利", *extra)
    rows = []
    total = undated = 0
    for raw in fleet._records(spec, fields):
        total += 1
        if fleet._blank(raw["发车时间"]):
            undated += 1
            continue
        stamp = road._registration_clock(raw["发车时间"])
        if stamp is None:
            raise ValueError("发车时间无效")
        if stamp >= fleet.CUTOFF:
            continue
        batch = raw["发车批次"]
        if fleet._blank(batch) or batch in seen:
            raise ValueError("发车批次缺失或重复")
        seen.add(batch)
        if any(fleet._blank(raw[k]) for k in (start, end, "车辆线路")):
            raise ValueError("方向字段缺失")
        kg, m3, pieces, tickets = (Fraction(str(raw[k])) for k in LOAD)
        if min(kg, m3, pieces, tickets) <= 0 or pieces.denominator != 1 or tickets.denominator != 1:
            raise ValueError("票件重方无效")
        cost = fleet._fen(raw[fee])
        components = [fleet._fen(raw[k]) for k in parts if not fleet._blank(raw[k])]
        if cost != (sum(components) if components else None):
            raise ValueError("车费与已填分项不符")
        amounts = {k: _money(raw[k]) for k in (("实际运费",) if old else INCOME)}
        rows.append(dict(day=stamp.date(), pair=(raw[start], raw[end]), route=raw["车辆线路"],
                         stop=points.get(raw[end]), task=None if fleet._blank(raw.get("任务号")) else raw["任务号"],
                         length_mm=fleet._length_mm(raw.get("车长")),
                         contract=None if fleet._blank(raw.get("车辆来源")) else raw["车辆来源"] == "合同",
                         tickets=tickets, pieces=pieces, kg=kg, tonne=kg/1000, m3=m3, density=kg/m3,
                         billable=max(kg/1000, m3*TONNES_PER_M3), fee_fen=cost,
                         margin_fen=_money(raw["单车毛利"]), **amounts))
    if total != spec["valid"]:
        raise ValueError("原表批次数与清单不符")
    priced = sum(r["fee_fen"] is not None for r in rows)
    return rows, dict(sha256=spec["sha256"], rows=total, undated=undated, prior=len(rows),
                      on_or_after=total-undated-len(rows), priced=priced, reconciled=priced, fee_field=fee)


def _directions(rows):
    pairs = Counter(r["pair"] for r in rows)
    origins = Counter(r["pair"][0] for r in rows)
    no_price = origins.keys() - {r["pair"][0] for r in rows if r["fee_fen"] is not None}
    stops = Counter(r["stop"] for r in rows if r["stop"])
    lanes = Counter()
    for point, count in stops.items():
        lanes[point.split("-")[0]] += count
    return dict(origins=len(origins), destinations=len({y for _, y in pairs}),
                origins_without_prices=len(no_price), batches_at_unpriced_origins=sum(origins[x] for x in no_price),
                route_labels=len({r["route"] for r in rows}), pairs=len(pairs),
                single_batch_pairs=sum(n == 1 for n in pairs.values()),
                max_batches_per_pair=max(pairs.values(), default=0),
                matched_batches=sum(stops.values()), matched_stops=len(stops), matched_lanes=len(lanes),
                batches_by_lane=dict(sorted(lanes.items())))


def _accounting(rows, field):
    residuals = [r[field] - r["fee_fen"] - r["margin_fen"] for r in rows
                 if None not in (r[field], r["fee_fen"], r["margin_fen"])]
    return dict(residual_fen=_summary(residuals), equal=residuals.count(0),
                negative=sum(x < 0 for x in residuals), positive=sum(x > 0 for x in residuals))


def _checks(rows):
    """验证方向是从登记金额复算两列均价。原表按元保留两位，此处按分比对。"""
    full = [r for r in rows if all(r[k] is not None for k in INCOME[:5])]
    matches = sum(r["运费"] == r["总运费"] - r["前端支出"] - r["后端支出"] + r["接货费支出"] for r in full)
    ratios = {}
    for col, unit in (("平均吨价", "tonne"), ("平均方价", "m3")):
        ratios[col] = {}
        for base in ("运费", "总运费", "fee_fen"):
            paired = [r for r in rows if None not in (r[col], r[base])]
            equal = sum(fleet._round_fen(r[base]/r[unit]) == r[col] for r in paired)
            ratios[col][base] = dict(n=len(paired), equal=equal)
    return dict(freight_identity=dict(n=len(full), equal=matches), unit_prices=ratios)


def _rate(values, units):
    samples = [Fraction(cost, unit) for cost, unit in zip(values, units, strict=True)]
    if len(samples) < 3:
        return dict.fromkeys((*QUANTILES, "weighted_mean"))
    return {key: _pair(value) for key, value in
            dict(**_quantiles(samples), weighted_mean=Fraction(sum(values), sum(units))).items()}


def _sample(rows):
    """每个费率分母取同一条有价记录的登记量。缺价、缺任务与多批任务各自保留。"""
    priced = [r for r in rows if r["fee_fen"] is not None]
    result = dict(n=len(priced), unpriced=len(rows)-len(priced),
                  days=len({r["day"] for r in priced}), directions=_directions(priced),
                  by_length_mm=dict(sorted(Counter(r["length_mm"] for r in priced).items())),
                  contract=sum(r["contract"] is True for r in priced),
                  source_unknown=sum(r["contract"] is None for r in priced),
                  above_reference_scale=sum(r["kg"] > 40000 or r["m3"] > Fraction("128.625") for r in priced),
                  weight_dominant=sum(r["tonne"] > TONNES_PER_M3*r["m3"] for r in priced),
                  volume_dominant=sum(r["tonne"] < TONNES_PER_M3*r["m3"] for r in priced))
    keys = ("fee_fen", "margin_fen", "kg", "m3", "density", "tickets", "pieces", "billable")
    result["batch"] = {k: _summary(r[k] for r in priced) for k in keys}
    for k in ("总运费", "运费", "平均吨价", "平均方价", "实际运费"):
        if rows and k in rows[0]:
            result["batch"][k] = _summary(r[k] for r in priced)
    for name, extra in (("purchase", 0), ("carrier_requirement", GOAL_FEN)):
        costs = [r["fee_fen"] + extra for r in priced]
        result[name] = {k: _rate(costs, [r[k] for r in priced]) for k in ("billable", "tonne", "m3", "tickets")}
    return result


def _aggregate(registry, points):
    seen, sources, tables = set(), {}, {}
    for source in fleet.SOURCES:
        tables[source], sources[source] = _read(registry[source], seen, points)
    old, recent = tables["F08"], tables["F09"] + tables["F10"]
    tasks = Counter(r["task"] for r in recent if r["task"] is not None)
    single = [r for r in recent if tasks[r["task"]] == 1]
    multi = [r for r in recent if tasks[r["task"]] > 1]
    groups = {"single": single, "all": recent, "legacy": old}
    groups.update({f"{name}_matched": [r for r in rows if r["stop"]] for name, rows in groups.items()})
    groups.update(multi=multi, single_contract=[r for r in single if r["contract"]])
    support = dict(candidate_points=len(points), candidate_lanes=len({x.split("-")[0] for x in points.values()}),
                   legacy=_directions(old), recent=_directions(recent),
                   common_pairs=len({r["pair"] for r in old} & {r["pair"] for r in recent}),
                   common_routes=len({r["route"] for r in old} & {r["route"] for r in recent}))
    counts = dict(tasks=len(tasks), single_batches=len(single), multi_batches=len(multi),
                  multi_tasks=sum(v > 1 for v in tasks.values()), missing_task=len(recent)-len(single)-len(multi))
    equations = dict(**_checks(recent), legacy_margin=_accounting(old, "实际运费"),
                     gross_margin=_accounting(recent, "总运费"), freight_margin=_accounting(recent, "运费"))
    return dict(sources=sources, tasks=counts, coverage=support, checks=equations,
                rates={k: _sample(rows) for k, rows in groups.items()})


def build():
    """只读企业原表和冻结点映射。只返回匿名汇总，不保存批号、任务号、部门和线路原标签。"""
    inventory = json.loads(fleet._verified(fleet.INVENTORY, fleet.INVENTORY_HASH, "车批清单"))

    def pin(alias, path, expected, origin):
        fleet._verified(path, expected, alias)
        return path

    points = road._point_map(pin, {"stop_mapping": POINTS_HASH})
    result = _aggregate({item["source"]: item for item in inventory}, points)
    result.update(inventory_sha256=fleet.INVENTORY_HASH, points_sha256=POINTS_HASH,
                  cutoff_exclusive=fleet.CUTOFF.isoformat() + "+08:00",
                  tonnes_per_m3=_pair(TONNES_PER_M3), carrier_goal_fen=GOAL_FEN,
                  actual_quote=None, actual_profit=None, verified_contracts=None)
    result["scope"] = dict(
        selection="只纳入有发车时间且早于截止点的记录。all 取 F09/F10，single 限任务号在此窗口内出现一次，"
                  "multi 出现多次，计次含无价批。single_contract 再限车辆来源为合同。legacy 为 F08，无任务号和车长。"
                  "各组重叠，不相加。任务号不代表实际物理车，登记时间不能证明报价当时可见。",
        direction="coverage 含无价批。_matched 只按到达部门或到站与候选点原标签同名。"
                  "同名不证明同线路、起点或里程，各线仅计批数，不据此制定线路价格。",
        units="各组 n、batch、directions 和费率均限有价批。source_unknown 指车辆来源未登记或无此列。"
              "金额和原表均价用分，重量 kg，体积 m³，密度 kg/m³。"
              "above_reference_scale 按 40 吨或 128.625 方筛查登记量，不推断实际车型、额定载重或可装性。",
        check="车费合计或运输费合计核对已填现付、现付油卡、到付、回付之和。均价按分四舍五入。"
              "运费核总运费减前后端加接货费支出，限五列齐。余差为实际运费或总运费或运费减登记车费再减单车毛利。"
              "收入侧字段只作登记参照，实收、实付与毛利扣项均待核。",
        rate="各批车费除以本批登记吨、方、票或计费吨，精确分/单位以分子分母表示，四种口径互斥。"
             "逐批等权线性插值，零基下标 (n−1)p。中位代表典型批，上下四分位表示批间差异，"
             "weighted_mean 用总额除总计费单位。不足三批不披露分位和费率。未按经营结果选样。",
        billable="计费吨取登记吨和 0.3125 倍登记方的较大值。换算假设取 30 吨/96 方或 40 吨/128 方，"
                 "后者将 128.625 方取整至 128 方。逐票取大再求和不小于整批取大，轻重混合时可能高估分摊基数。"
                 "未建立票车关联，偏差量未知。",
        boundary="purchase 为固定服务的运输支出分摊情景。carrier_requirement 仅测算假设承运人每批另需 3000 元时的"
                 "收入要求，不参与采购校准。两者均非企业零担报价，不与收入或彼此叠加。")
    return result
