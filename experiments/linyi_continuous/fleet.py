"""有限车源情景。只输出原表汇总与假设模板，不输出批次、任务或网点标识。"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
from math import prod
from pathlib import Path
from statistics import median

import openpyxl


ROOT = Path(__file__).resolve().parents[2]
ENTERPRISE = ROOT.parent / "企业数据"
INVENTORY = ROOT / "research/r32_real_data_audit/manifests/inventory.json"
INVENTORY_HASH = "7814e58ce0e24ff3c2cbe43b9d3e94c1ed2abadc87de4bcd97306974264aeceb"
CATALOG = ROOT / "reference/social_fleet_vehicle_catalog_v1.json"
CATALOG_HASH = "ef761cf128533d0f4a7ba832eb107c3fa412910c6767c245d62a5ff98505ed19"
CUTOFF = datetime(2026, 4, 1)
SOURCES = ("F08", "F09", "F10")
# 长、宽、高、门宽、门高 (mm)，载重 (kg)，名义容积 (m³)。三种已有车型见 LY-OPS §4.3。
MODELS = {
    "4.2米": (4200, 2100, 2200, 2000, 2100, 2000, 20),
    "6.8米": (6800, 2450, 3000, 2400, 2900, 10000, 50),
    "9.6米": (9600, 2450, 3000, 2400, 2900, 18000, 71),
    "13米": (13000, 2450, 3000, 2400, 2900, 30000, 96),
    "17.5米": (17500, 2450, 3000, 2400, 2900, 40000, 131),
}


def _verified(path, expected, label):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"{label} 的 SHA-256 与冻结记录不符")
    return raw


def _records(spec, fields):
    source = spec["source"]
    path = (ENTERPRISE / spec["file"]).resolve()
    if not path.is_relative_to(ENTERPRISE.resolve()):
        raise ValueError(f"{source} 文件超出受控目录")
    data = _verified(path, spec["sha256"], source)
    with closing(openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True)) as book:
        rows = book[spec["sheet"]].values
        header = next(rows)
        if any(header.count(k) != 1 for k in fields):
            raise ValueError(f"{source} 缺列或列名重复")
        positions = {k: header.index(k) for k in fields}
        for i, row in enumerate(rows, 2):
            if i not in spec["nonrecord_rows"]:
                yield {key: row[j] for key, j in positions.items()}


def _blank(value):
    return value is None or not str(value).strip()


def _fen(value):
    if _blank(value):
        return None
    amount = Fraction(str(value)) * 100
    if amount.denominator != 1 or amount < 0:
        raise ValueError("运输费须为非负整分金额")
    return int(amount)


def _summary(values):
    mid = median(values) if values else None
    return dict(n=len(values), min_fen=min(values, default=None), max_fen=max(values, default=None),
                median_fen=int(mid) if mid is not None and mid == int(mid) else mid)


def _length_mm(value):
    if _blank(value):
        return "unknown"
    length = Fraction(str(value)) * 1000
    if length.denominator != 1 or length <= 0:
        raise ValueError("车长须能精确折算为正整数毫米")
    return str(int(length))


def _audit(registry):
    evidence, seen, tasks = {}, set(), Counter()
    anchor_tasks, anchor_fees = [], []
    for source in SOURCES:
        spec = registry[source]
        old = source == "F08"
        fee = "运输费合计" if old else "车费合计"
        parts = ("现付运输费", "现付油卡费", "到付运输费", "回付运输费") if old else (
            "现付车费", "现付油卡费", "到付车费", "回付车费")
        attributes = ("需求车型",) if old else ("车长", "车辆来源", "任务号")
        fields = ("发车批次", "发车时间", fee, *parts, *attributes)
        fees, by_length, counts = [], defaultdict(list), Counter()
        total = missing = prior = matched = contracts = requested = 0
        for row in _records(spec, fields):
            batch = row["发车批次"]
            if _blank(batch) or batch in seen:
                raise ValueError(f"{source} 发车批次为空或重复")
            seen.add(batch)
            total += 1
            stamp = row["发车时间"]
            if _blank(stamp):
                missing += 1
                continue
            clock = str(stamp).strip()
            if not (" " in clock or "T" in clock):
                raise ValueError(f"{source} 发车时间缺少时分")
            if datetime.fromisoformat(clock) >= CUTOFF:
                continue
            prior += 1
            price = _fen(row[fee])
            if price is not None:
                fees.append(price)
                matched += sum(_fen(row[k]) or 0 for k in parts) == price
            if old:
                requested += not _blank(row["需求车型"])
                continue
            length = _length_mm(row["车长"])
            counts[length] += 1
            if price is not None:
                by_length[length].append(price)
            task = row["任务号"]
            if not _blank(task):
                tasks[task] += 1
            if row["车辆来源"] == "合同":
                contracts += 1
                if length == "13000" and price is not None:
                    anchor_tasks.append(task)
                    anchor_fees.append(price)
        if total != spec["valid"] or matched != len(fees):
            raise ValueError(f"{source} 批次数或车费分项对账不符")
        stats = dict(sha256=spec["sha256"], rows=total, missing_departure=missing, prior=prior,
                     on_or_after=total-missing-prior, fee_field=fee, prior_prices=_summary(fees),
                     prior_parts_matched=matched, prior_price_missing=prior-len(fees))
        if old:
            stats.update(prior_requested_type=requested, length_field=None)
        else:
            stats.update(prior_contract=contracts, prior_by_length_mm={
                k: dict(rows=v, **_summary(by_length[k])) for k, v in sorted(counts.items())})
        evidence[source] = stats
    if not anchor_fees or min(anchor_fees) <= 0 or any(tasks[key] != 1 for key in anchor_tasks):
        raise ValueError("13米合同车锚点缺失或无法核实为截止前单批任务")
    return evidence, _summary(anchor_fees)


def _curve(catalog):
    if (catalog["mode"], catalog["quote_unit"], catalog["primary_quote"]) != (
            "SIMULATED", "CNY_PER_TRANSPORT_TASK", "freight"):
        raise ValueError("车型目录价格口径不符")
    rows = catalog["vehicles"]
    if [r["label"] for r in rows] != ["6.8米×1", "9.6米×1", "13.75米×1", "17.5米×1"]:
        raise ValueError("车型目录单车规格不符")
    a, b, c, d = (Fraction(r["freight"]) for r in rows)
    small = a - (b-a) * Fraction(6800-4200, 9600-6800)
    anchor = b + (c-b) * Fraction(13000-9600, 13750-9600)
    if not 0 < small < a < b < anchor < c < d:
        raise ValueError("运输费曲线必须为正且递增")
    return {4200: small, 6800: a, 9600: b, 13000: anchor, 17500: d}


def _round_fen(x):
    return int(x + Fraction(1, 2))


def _templates(curve, anchor_fen):
    for model, (length, w, h, dw, dh, kg, m3) in MODELS.items():
        full = [length, w, h]
        limit = min(prod(full), m3 * 10**9)
        value = Fraction(anchor_fen) * curve[length] / curve[13000]
        geometry = "情景新增规格" if length in (4200, 13000) else "沿用 LY-OPS §4.3 模拟规格"
        for source, quantity, seconds, note in (
            ("CONTRACT", 2, 1800, "合同包车，按曲线整车价"),
            ("HIRED", 2, 7200, "外调包车，加价10%"),
            ("SLOT", 1, 3600, "买方一次包下后门起连续半厢，按半价加收20%，只付 slot_cost_fen"),
        ):
            slot = source == "SLOT"
            divisor = 2 if slot else 1
            cost = _round_fen(value * (Fraction(11, 10) if source == "HIRED" else 1))
            yield dict(code=f"{source}_{length}", source=source, model=model, note=f"{geometry}。{note}",
                       mm=[length // divisor, w, h], door_mm=[dw, dh], payload_g=kg*1000 // divisor,
                       limit_mm3=limit // divisor, full_mm=full.copy(), full_payload_g=kg*1000,
                       full_limit_mm3=limit, quantity=quantity, response_s=seconds, turn_s=172800,
                       cost_fen=cost, slot_cost_fen=_round_fen(cost * Fraction(3, 5)) if slot else None)


def build():
    """按全厢长度升序，每个规格依次列出合同、外调、购位三个独立有限池。"""
    inventory = json.loads(_verified(INVENTORY, INVENTORY_HASH, "车辆表清单"))
    catalog = json.loads(_verified(CATALOG, CATALOG_HASH, "车型目录"))
    history, anchor = _audit({r["source"]: r for r in inventory})
    curve = _curve(catalog)
    fleet = list(_templates(curve, anchor["median_fen"]))
    evidence = dict(
        inventory_sha256=INVENTORY_HASH, catalog_sha256=CATALOG_HASH, sources=history,
        departure_before="2026-04-01T00:00:00+08:00",
        scope="仅按发车时间筛选。F08 为上年需求车型，无车长，单列。四项之和仅核账，付款、报价可见时点未知。",
        anchor=anchor, anchor_rule="F09/F10 截止前13米合同有价批次的车费合计中位数。核实任务号在窗口内各出现一次。",
        curve={str(k): [v.numerator, v.denominator] for k, v in curve.items()},
        curve_rule="同一仿真目录单车每任务 freight，分子分母以元计。13米在9.6与13.75间线性插值，"
                   "4.2米沿6.8至9.6斜率外推。合同价按曲线与13米之比缩放，外调再乘1.1，各自四舍五入至分。",
        fleet_rule="6.8、9.6、17.5米沿用 experiments/linyi_operations/study.md §4.3，"
                   "4.2和13米规格为假设。各池并行数、响应秒数、离场后最低周转48小时均为假设。",
        slot_rule="假设 x=0 为后门，连续半厢，限重限容均减半。整车合同参考分价乘0.6四舍五入，"
                  "仅买方支出，无附加收入。其余半厢、卖方成本与实车可用性未知。",
        limits="不证明同线同距。未另估线路差价、等待、保底、税费等，历史登记不等于实际报价或利润。",
        actual_profit=None, actual_quote=None, simulated=True)
    return fleet, evidence
