"""Read-only projection of a sealed LY-CONT input batch to controlled CSV tables."""

import csv
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from pathlib import Path

from experiments.linyi_service import box_cycles


RAW = "企业原始"
CALC = "计算"
SIM = "仿真生成"
MIXED = "混合"
UNKNOWN = "未知"
DAY = 86400
WINDOWS = (7, 14, 30)
TZ = timezone(timedelta(hours=8))
TAIL = "source/experiments/linyi_warehouse/scenario.json"
NAMES = {
    "templates": "票模板.csv",
    "pieces": "逐件拆分.csv",
    "units": "装具.csv",
    "orders": "到货路径.csv",
    "vehicles": "车源.csv",
    "dictionary": "字段字典.csv",
}
CODES = tuple(f"{pool}_{length}" for length in (4200, 6800, 9600, 13000, 17500)
              for pool in ("CONTRACT", "HIRED", "SLOT"))


@dataclass(frozen=True)
class Column:
    name: str
    category: str
    unit: str
    source: str
    meaning: str
    key: str | None = None

    def value(self, row):
        value = row
        for key in (self.key or self.name).split("."):
            value = value[int(key)] if isinstance(value, list) else value.get(key)
            if value is None:
                break
        return value


def _dims(prefix, category, source, key, meaning):
    return tuple(Column(f"{prefix}_{axis}_mm", category, "mm", f"{source}[{i}]", f"{meaning}{label}", f"{key}.{i}")
                 for i, (axis, label) in enumerate(zip("lwh", "长宽高", strict=True)))


TEMPLATE = (
    Column("template_id", CALC, "开发键", "templates.json:id", "去标识的票模板主键", "id"),
    Column("lane_id", CALC, "开发键", "templates.json:lane ← F11 G列受控映射", "研究线路标签", "lane"),
    Column("stop_id", CALC, "开发键", "templates.json:stop ← F11 G列受控映射", "研究目的点标签", "stop"),
    Column("opened_at", RAW, "ISO 8601 UTC+08:00", "F11 E列 → row_index.json:opened_s ＋ support.json:anchor", "模板源记录开单时刻，统一表示为当地时区"),
    Column("estimated_arrival_s", SIM, "s，自首日零点", "templates.json:scans[0] ← CLOCK 估计种子101", "模板估计到场时刻，供共同需求流使用", "scans.0"),
    Column("actual_arrival_s", UNKNOWN, "s，自首日零点", "待补企业实测到场", "实际到场时刻，冻结数据缺失"),
    Column("measured_scan_s", UNKNOWN, "s，自首日零点", "F11 缺实际入库扫描列，AP为代收运费", "实际扫描完成时刻，冻结数据缺失"),
    Column("actual_service_deadline_s", UNKNOWN, "s，自首日零点", "待补实际发车服务合同与扫描时刻", "实际业务发车期限，冻结数据缺失"),
    Column("pieces", RAW, "件", "F11 K列 → templates.json:pieces", "整票申报件数"),
    Column("weight_g", RAW, "g", "F11 L列 → templates.json:weightG", "申报重量，按 kg 原值换算", "weightG"),
    Column("declared_volume_mm3", RAW, "mm³", "F11 M列 → templates.json:declaredMm3", "申报体积，按 m³ 原值换算", "declaredMm3"),
    Column("gross_freight_fen", RAW, "分", "F11 T列 → templates.json:freightFen", "登记合计运费，作为发运票的次口径收入代理", "freightFen"),
    Column("net_freight_fen", RAW, "分", "F11 AN列 → templates.json:netFreightFen", "登记净运费，作为发运票的主口径收入代理", "netFreightFen"),
    Column("kind", CALC, "枚举", "templates.json:kind ← LY-SVC C1 CHECK", "C1 货物作业类别 AUTO 自动、FORM 专具、NEW 条件复量、HOLD 留置"),
    Column("original_path", CALC, "枚举", "templates.json:originalPath ← cargo._route", "本版单票几何筛选前，沿用 C1 CHECK 的处置分类", "originalPath"),
    Column("path", CALC, "枚举", "templates.json:path ← inputs.normalize", "本版处置分类 ORDINARY 普通、SPECIAL 专具、EXTERNAL 外评、BLOCKED 阻断"),
    Column("check_unsent", CALC, "0/1", "templates.json:checkUnsent ← C1 CHECK kind=HOLD", "原 CHECK 未发标志，原 940 票统计分母", "checkUnsent"),
    Column("check_reason", CALC, "原因码", "templates.json:checkReason ← LY-SVC C1 CHECK reason", "原 940 票逐票归因，空白表示该票无原未发归因", "checkReason"),
    Column("cargo_gate_reason", CALC, "原因码", "templates.json:reason ← C1 gate/version", "所选货物分支的准入门槛或留置原因", "reason"),
    Column("singleton_refusal", CALC, "原因码", "templates.json:refusal ← inputs.normalize", "现存装具未通过所有车源的单票筛选时记为 SINGLETON_SCREEN", "refusal"),
    Column("send", CALC, "0/1", "templates.json:send ← any(fit)", "本版存在通过单票筛选的车源"),
    Column("hard", CALC, "0/1", "templates.json:hard ← cargo._route", "综合品名线索与冻结风险的强制隔离标志"),
    Column("generic", CALC, "0/1", "templates.json:generic ← LY-SVC C1 CHECK", "宽泛货名线索标志"),
    Column("reentry", CALC, "0/1", "templates.json:reentry ← LY-SVC C1 CHECK", "C1 条件复核回线标志，实际本版处置见 path"),
    Column("flags", CALC, "JSON数组", "templates.json:flags ← 冻结货形分类", "登记文本中提取的风险或属性标志"),
    Column("side", CALC, "枚举", "templates.json:side ← LY-SVC C1 CHECK", "C1 冻结分组 A/B"),
    Column("zone", CALC, "枚举", "templates.json:zone ← inputs.normalize", "接货后研究分区 IN、WAIT 或 ISO"),
) + tuple(Column(name, CALC, unit, f"templates.json:clues.{key} ← LY-SVC keys.json", meaning, f"clues.{key}")
          for name, key, unit, meaning in (
              ("name_group", "group", "枚举", "由 F11 J 列品名归组，保留类别标签"),
              ("cargo_hint", "hint", "枚举", "品名或申报量导出的货形分型线索"),
              ("evidence_ref", "ref", "枚举", "旧历史量纲支持状态"),
              ("name_red_flags", "redFlags", "JSON数组", "由 F11 J 列品名筛查提取的风险类别"),
              ("legacy_hard", "hard", "0/1", "旧分类的隔离风险标志"),
              ("legacy_generic", "generic", "0/1", "旧分类的宽泛标志"),
              ("legacy_kind", "oldKind", "枚举", "上游基线的作业类别"),
              ("legacy_reason", "oldReason", "原因码", "上游基线处置的原因"),
              ("legacy_signals", "oldSignals", "JSON数组", "上游基线的风险或弱证据标签"),
              ("legacy_route", "oldRoute", "枚举", "上游基线的处置分类"),
              ("legacy_hint", "oldHint", "枚举", "上游基线的外形线索类别"),
          )) + tuple(Column(f"fit_{code.lower()}", CALC, "0/1", f"templates.json:fit[{i}] ← model.json:fleet[{i}] / loading.plan",
                            f"{code} 单票定序、不旋转、三维及限值筛选结果", f"fit.{i}")
                      for i, code in enumerate(CODES)) + (
    Column("unit_count", CALC, "列或具", "templates.json:units", "货形模板装具记录数，含只保留条件模板的筛出货物"),
    Column("admitted_stock", CALC, "JSON对象", "templates.json:stock ← inputs.normalize", "本批次生效的库存扣减需求，未准入为空对象。库存数量与装具摆位数分别记录", "stock"),
    Column("carrier", SIM, "枚举", "templates.json:article.carrier ← C1 工程假设", "首具类型。全票各具见装具表", "article.carrier"),
    Column("fixture", SIM, "枚举", "templates.json:article.fixture ← C1 工程假设", "首具型号", "article.fixture"),
    Column("shape", SIM, "枚举", "templates.json:article.shape ← C1 工程假设", "假设单件外形类别", "article.shape"),
) + _dims("article", SIM, "templates.json:article.mm", "article.mm", "假设单件的") + (
    Column("orientation", SIM, "枚举", "templates.json:article.orientation", "FIXED_XYZ 表示保持长宽高顺序，无装载旋转", "article.orientation"),
    Column("stack", SIM, "枚举", "templates.json:article.stack", "装具内部采用的堆码方式", "article.stack"),
    Column("max_layers", SIM, "层", "templates.json:article.maxLayers", "装具内部假设最高层数", "article.maxLayers"),
    Column("cross_unit_stack", SIM, "0/1", "templates.json:article.crossUnitStack", "研究是否允许跨装具堆叠", "article.crossUnitStack"),
    Column("cross_ticket_stack", SIM, "0/1", "templates.json:article.crossTicketStack", "研究是否允许跨票堆叠", "article.crossTicketStack"),
    Column("direct_top_prohibited", SIM, "0/1", "templates.json:article.directTopProhibited", "假设直接压在货件顶面是否禁止", "article.directTopProhibited"),
    Column("max_top_load_g", SIM, "g", "templates.json:article.maxTopLoadG ← C1 pallet.topLoadG", "SKID 同列同件的假设直接上压限值，未设限值处留空", "article.maxTopLoadG"),
    Column("max_column_g", SIM, "g", "templates.json:article.maxColumnG ← C1 loose.maxColumnG", "LOOSE 同列假设总重限值", "article.maxColumnG"),
    Column("measured_top_limit_g", UNKNOWN, "g", "templates.json:article.measuredTopLimitG", "实测承压强度上限，冻结数据缺失", "article.measuredTopLimitG"),
) + _dims("measured_article", UNKNOWN, "templates.json:article.measuredMm", "article.measuredMm", "实测单件的") + (
    Column("profile_proof", SIM, "枚举", "templates.json:article.proof", "条件性货形依据，含单规复核、假设专具或条件构造", "article.proof"),
    Column("actual_release", SIM, "0/1", "templates.json:article.actualRelease", "研究是否提供实车放行，固定为否", "article.actualRelease"),
    Column("origin_unload_s", SIM, "s/票", "templates.json:steps[0:3] 中 UNLOAD", "始发收货卸车名义时间。系整票工序"),
    Column("intake_s", CALC, "s/票", "templates.json:steps[0:3] 工序秒数求和", "本版票内收货、复核和移交路径的名义串行时间，排队另计"),
    Column("intake_labor_person_s", CALC, "人·s/票", "templates.json:intake_people_s ← inputs.normalize", "本版收货工序按参与人数折算的名义人工量", "intake_people_s"),
    Column("prep_s", CALC, "s/票", "templates.json:steps[3] 工序秒数求和", "本版齐货准备工序名义作业时间，含模型采用的空返工序"),
    Column("prep_labor_person_s", CALC, "人·s/票", "templates.json:prep_people_s ← inputs.normalize", "本版齐货准备工序按参与人数折算的名义人工量", "prep_people_s"),
    Column("nominal_load_x0_s", CALC, "s/票", "装具.csv:nominal_load_x0_s 按票相加", "本版可准入票在每具 x=0 参考位的名义装车动作和"),
    Column("destination_unload_marginal_s", CALC, "s/票", "仓库情景:downstream.unloadPerUnitS × 几何摆位数", "可准入票的名义卸具工时，车级准备和签收时间另加"),
    Column("measured_destination_unload_s", UNKNOWN, "s/票", "templates.json:article.destinationUnloadS", "目的地实测卸货工时，冻结数据缺失", "article.destinationUnloadS"),
)

PIECE = (
    Column("template_id", CALC, "开发键", "pieces.json:ticket → templates.json:id", "关联票模板", "ticket"),
    Column("piece_no", CALC, "件序", "pieces.json:piece ← cargo.iter_pieces", "票内从 1 起的件序", "piece"),
    Column("weight_g", CALC, "g", "pieces.json:weightG ← F11 L列按件整数均摊", "先序件各优先分 1 g 余量", "weightG"),
    Column("declared_volume_mm3", CALC, "mm³", "pieces.json:declaredMm3 ← F11 M列按件整数均摊", "先序件各优先分 1 mm³ 余量，和票侧申报体积守恒", "declaredMm3"),
    Column("unit_id", SIM, "开发键", "pieces.json:unit → templates.json:units[].id", "关联假设装具，无安排则留空", "unit"),
    Column("carrier", SIM, "枚举", "pieces.json:carrier", "假设装具类别"),
) + _dims("article", SIM, "pieces.json:articleMm", "articleMm", "假设单件的") + (
    Column("slot", SIM, "列序", "pieces.json:slot ← cargo.iter_pieces", "装具内横纵平面位置的编排序"),
    Column("layer", SIM, "层序", "pieces.json:layer ← cargo.iter_pieces", "装具内从底层起的假设层号"),
    Column("direct_top_load_g", CALC, "g", "pieces.json:directTopLoadG ← cargo.iter_pieces", "按同列分摊质量计算的施加上压，0 表示该模型未施加直接上压。无具留空", "directTopLoadG"),
)

UNIT = (
    Column("template_id", CALC, "开发键", "templates.json:id", "装具所属模板"),
    Column("unit_id", SIM, "开发键", "templates.json:units[].id", "装具模板主键", "id"),
    Column("carrier", SIM, "枚举", "templates.json:units[].carrier", "装具类别，LOOSE 为原封散件列"),
    Column("fixture", SIM, "枚举", "templates.json:units[].fixture 或 carrier", "专具型号，常规装具沿用类型编码"),
    Column("proof", SIM, "枚举", "templates.json:units[].proof", "该装具的条件性构造依据"),
    Column("send", CALC, "0/1", "templates.json:send", "所属票是否有任一车源可准入"),
    Column("first", SIM, "件序", "templates.json:units[].first", "所属票的起始件序，含该件"),
    Column("last", SIM, "件序", "templates.json:units[].last", "所属票的结束件序，含该件"),
    Column("pieces", CALC, "件", "templates.json:units[].pieces", "该具承载件数"),
) + _dims("outer", SIM, "templates.json:units[].mm", "mm", "装具含货外廓") + (
    Column("net_g", CALC, "g", "templates.json:units[].netG ← 整票申报重量分摊", "具内货件质量合计", "netG"),
    Column("tare_g", SIM, "g", "templates.json:units[].tareG", "假设装具皮重", "tareG"),
    Column("gross_g", CALC, "g", "templates.json:units[].grossG ← netG + tareG", "装具含货毛重", "grossG"),
    Column("declared_volume_mm3", CALC, "mm³", "templates.json:units[].declaredMm3 ← 整票申报体积分摊", "具内货件分摊申报体积合计", "declaredMm3"),
    Column("grid", SIM, "JSON数组", "templates.json:units[].grid", "装具内网格的列、行和层"),
    Column("lift_mm", SIM, "mm", "templates.json:units[].liftMm", "装具假定举升高度", "liftMm"),
    Column("static_margin_mm", CALC, "mm", "templates.json:units[].staticMarginMm", "适用时的静态裕量", "staticMarginMm"),
    Column("staged_margin_mm", CALC, "mm", "templates.json:units[].stagedMarginMm", "适用时的暂存裕量", "stagedMarginMm"),
    Column("load_cycles", CALC, "次/具", "box_cycles.plan", "LOOSE 逐箱各一循环，其余按具一循环"),
    Column("load_position_s", SIM, "s/循环", "templates.json:units[].times.POSITION", "每循环的对位名义时间", "times.POSITION"),
    Column("load_present_s", SIM, "s/循环", "templates.json:units[].times.{FORM_}PRESENT", "每循环的交接名义时间"),
    Column("load_return_base_s", SIM, "s/循环", "templates.json:units[].times.{FORM_}LOAD / LOOSE=64 s", "单循环往返基准时间，厢内距离加时另计"),
    Column("nominal_load_x0_s", CALC, "s/具", "loading._placement / cargo.load_cycles", "装具前缘在后门基准 x=0 时的装车动作和"),
    Column("destination_unload_marginal_s", SIM, "s/摆位", "仓库情景:downstream.unloadPerUnitS", "每具摆位名义卸具工时，另有每车固定准备和签收时间"),
    Column("work_times", SIM, "JSON对象，值为s", "templates.json:units[].times", "条件性装具各动作名义时间表", "times"),
    Column("measured_destination_unload_s", UNKNOWN, "s/具", "目的地实际卸具工时待测", "冻结数据缺实测逐具卸货用时"),
)

ORDER = (
    Column("order_id", SIM, "开发键", "orders.json:id ← demand.generate", "路径实例主键。首日沿用模板号，后续为 D 日序和当日编号", "id"),
    Column("template_id", SIM, "开发键", "orders.json:base → templates.json:id", "首日逐模板纳入，后续以种子有放回抽整票", "base"),
    Column("day_no", CALC, "日序，从1起", "orders.json:day + 1", "开发到货日序"),
    Column("arrival_s", SIM, "s，自首日零点", "orders.json:arrival_s ← day×86400 + template.scans[0]", "共同路径的模拟到场时刻"),
    Column("arrival_basis", MIXED, "枚举", "orders.json:day / demand.generate", "第 1 日为源队列及估计到场时钟，后续为有放回合成需求"),
) + tuple(Column(f"in_{window}d", CALC, "0/1", f"orders.json:arrival_s < {window}×86400", f"是否进入开发 {window} 天需求窗")
          for window in WINDOWS)

VEHICLE = (
    Column("vehicle_source_id", SIM, "开发键", "vehicles.json:templates[].code", "车型与车源池的唯一组合键", "code"),
    Column("vehicle_pool", SIM, "枚举", "vehicles.json:templates[].source", "合同 CONTRACT、外调 HIRED、购位 SLOT", "source"),
    Column("model", SIM, "车型标签", "vehicles.json:templates[].model", "按全厢长度标记的假设车型"),
) + _dims("usable", SIM, "vehicles.json:templates[].mm", "mm", "研究可用厢体的") + _dims(
    "full", SIM, "vehicles.json:templates[].full_mm", "full_mm", "全厢的") + (
    Column("door_width_mm", SIM, "mm", "vehicles.json:templates[].door_mm[0]", "后门净宽", "door_mm.0"),
    Column("door_height_mm", SIM, "mm", "vehicles.json:templates[].door_mm[1]", "后门净高", "door_mm.1"),
    Column("payload_g", SIM, "g", "vehicles.json:templates[].payload_g", "可用载重，购位按半厢限重"),
    Column("full_payload_g", SIM, "g", "vehicles.json:templates[].full_payload_g", "全厢假设载重"),
    Column("limit_mm3", SIM, "mm³", "vehicles.json:templates[].limit_mm3", "可用限容，购位按半厢限容"),
    Column("full_limit_mm3", CALC, "mm³", "vehicles.json:templates[].full_limit_mm3", "全厢几何容积与名义限容的较小值"),
    Column("quantity", SIM, "采购配额", "vehicles.json:templates[].quantity", "车源池内并行配额"),
    Column("response_s", SIM, "s", "vehicles.json:templates[].response_s", "叫车后假定的响应时间"),
    Column("turn_s", SIM, "s", "vehicles.json:templates[].turn_s", "离场后相应采购配额的名义冷却时间"),
    Column("whole_vehicle_cost_fen", MIXED, "分/次", "vehicles.json:templates[].cost_fen ← 截点前 F09 三条 13 米合同记录的中位数 × 仿真车型曲线", "整车采购参考价。外调上浮 10%，购位池的此列只作整车参考", "cost_fen"),
    Column("slot_cost_fen", MIXED, "分/次", "vehicles.json:templates[].slot_cost_fen ← 0.6 × 整车合同参考分价", "购位假设支出，整车池留空"),
    Column("note", SIM, "文本", "vehicles.json:templates[].note", "冻结车型及车源假设的说明"),
)

DICTIONARY = (
    Column("table", CALC, "文件名", "tables.py:NAMES", "字段所在 CSV"),
    Column("field", CALC, "列名", "tables.py:Column.name", "CSV 首行的字段标识"),
    Column("category", CALC, "枚举", "tables.py:Column.category", "字段的来源分类"),
    Column("unit", CALC, "单位或类型", "tables.py:Column.unit", "字段的记录单位或编码"),
    Column("source", CALC, "来源说明", "tables.py:Column.source", "字段的输入和处理链路"),
    Column("meaning", CALC, "文本", "tables.py:Column.meaning", "字段定义及适用条件"),
)
SCHEMAS = dict(templates=TEMPLATE, pieces=PIECE, units=UNIT, orders=ORDER,
               vehicles=VEHICLE, dictionary=DICTIONARY)


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _sealed(root, name, hashes):
    data = (root / name).read_bytes()
    _need(sha256(data).hexdigest() == hashes[name], f"输入封存哈希不符: {name}")
    return json.loads(data)


def _cell(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n"))
                                   or value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))):
        return "'" + value
    return value


def _write(out, table, rows):
    schema = SCHEMAS[table]
    with (out / NAMES[table]).open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([column.name for column in schema])
        count = 0
        for row in rows:
            writer.writerow([_cell(column.value(row)) for column in schema])
            count += 1
    return count


def _ids(rows, key):
    index = {row[key]: row for row in rows}
    _need(len(index) == len(rows), f"重复主键: {key}")
    return index


def _unit(row, unit, per_unit_unload):
    times = unit["times"]
    prefix = "FORM_" if "FORM_LOAD" in times else ""
    cycles = len(box_cycles.plan(unit))
    present = times[prefix + "PRESENT"]
    base = 64 if unit["carrier"] == "LOOSE" else times[prefix + "LOAD"]
    distance = 3 * ((unit["mm"][0] + 1999) // 2000)
    return dict(unit, template_id=row["id"], send=row["send"], fixture=unit.get("fixture", unit["carrier"]),
                load_cycles=cycles, load_present_s=present, load_return_base_s=base,
                nominal_load_x0_s=cycles * (times["POSITION"] + present + base + distance),
                destination_unload_marginal_s=per_unit_unload)


def _template(row, units, opening):
    intake = [step for group in row["steps"][:3] for step in group]
    admitted = row["send"]
    return dict(row, opened_at=opening.isoformat(), unit_count=len(units),
                origin_unload_s=sum(step["seconds"] for step in intake if step["op"] == "UNLOAD"),
                intake_s=sum(step["seconds"] for step in intake),
                prep_s=sum(step["seconds"] for step in row["steps"][3]),
                nominal_load_x0_s=sum(unit["nominal_load_x0_s"] for unit in units) if admitted else None,
                destination_unload_marginal_s=sum(unit["destination_unload_marginal_s"] for unit in units)
                if admitted else None)


def _orders(rows, index, dataset):
    ids = _ids(rows, "id")
    anchor = set()
    counts = Counter()
    previous = (-1, "")
    for row in rows:
        key, base, day, arrival = (row[name] for name in ("id", "base", "day", "arrival_s"))
        _need(base in index and 0 <= day < WINDOWS[-1] and arrival == day * DAY + index[base]["scans"][0]
              and (arrival, key) >= previous, "到货路径模板引用、时间或排序不符")
        if day == 0:
            _need(key == base, "首日实例键与模板键不符")
            anchor.add(base)
        else:
            _need(re.fullmatch(fr"D{day:02d}-[0-9]{{4,}}", key) and key not in index, "合成实例键不符")
        counts[day] += 1
        previous = (arrival, key)
    _need(anchor == index.keys() and len(ids) == dataset["total"]
          and list(WINDOWS) == dataset["windows"] and len(dataset["days"]) == WINDOWS[-1]
          and [counts[d] for d in range(WINDOWS[-1])] == [day["tickets"] for day in dataset["days"]],
          "到货路径规模与封存汇总不符")
    return {window: sum(counts[d] for d in range(window)) for window in WINDOWS}


def _order_row(row):
    day = row["day"]
    return dict(row, day_no=day + 1, arrival_basis="SYNTHETIC_RESAMPLE" if day else "F11_COHORT_ESTIMATED_ARRIVAL",
                **{f"in_{window}d": row["arrival_s"] < window * DAY for window in WINDOWS})


def _pieces(rows, templates, units):
    counts, grams, volumes, unit_counts = Counter(), Counter(), Counter(), Counter()
    seen = set()
    for piece in rows:
        key, seq, uid = piece["ticket"], piece["piece"], piece["unit"]
        _need(key in templates and 1 <= seq <= templates[key]["pieces"] and (key, seq) not in seen,
              "逐件模板引用、件序或唯一性不符")
        if uid is None:
            _need(not templates[key]["units"], "有具模板的逐件装具链接缺失")
        else:
            unit = units.get(uid)
            _need(unit is not None and unit["template_id"] == key and unit["first"] <= seq <= unit["last"],
                  "逐件装具链接与件序不符")
            unit_counts[uid] += 1
        counts[key] += 1
        grams[key] += piece["weightG"]
        volumes[key] += piece["declaredMm3"]
        seen.add((key, seq))
    _need(all((counts[key], grams[key], volumes[key]) == (row["pieces"], row["weightG"], row["declaredMm3"])
              for key, row in templates.items()), "逐件与票模板的件重方不守恒")
    _need(all(unit_counts[key] == unit["pieces"] and unit["grossG"] == unit["netG"] + unit["tareG"]
              for key, unit in units.items()), "逐件与装具的件数或装具重量不符")


def export(source: Path, public: Path, out: Path) -> dict:
    """Export sealed inputs once into a new controlled directory supplied by the caller."""
    _need(not any(out.resolve().is_relative_to(root.resolve()) for root in (source, public)),
          "导出不得写入封存输入目录")
    manifest = json.loads((public / "manifest.json").read_bytes())
    _need(manifest["status"] == "SUCCESS" and manifest["mode"] == "inputs"
          and manifest["run_id"] == source.name == public.name, "输入批次身份不符")
    hashes, private_hashes = manifest["outputs"], manifest["private_hashes"]
    raw, pieces, orders, row_index, model = (_sealed(source, name + ".json", private_hashes) for name in
                                            ("templates", "pieces", "orders", "row_index", "model"))
    vehicles, dataset, lineage, support, history = (_sealed(public, name + ".json", hashes) for name in
                                                     ("vehicles", "dataset", "lineage", "support", "history"))
    fleet = vehicles["templates"]
    _need(fleet == model["fleet"] and tuple(row["code"] for row in fleet) == CODES, "15 车源模板与准入顺序不符")
    tail = _sealed(public, TAIL, hashes)["downstream"]
    anchor = date.fromisoformat(support["anchor"])
    index = _ids(raw, "id")
    _need(index.keys() == row_index.keys() and len(index) == lineage["totals"]["tickets"]
          and len(pieces) == lineage["totals"]["pieces"], "冻结模板或逐件规模不符")
    reasons = Counter(row["checkReason"] for row in raw if row["checkUnsent"])
    _need(sum(reasons.values()) == history["control"]["transferred"] and reasons == dataset["reasons"],
          "原 CHECK 未发数或归因不符")
    windows = _orders(orders, index, dataset)
    templates, units = [], []
    for row in raw:
        key = row["id"]
        _need(re.fullmatch(r"C[0-9]{4}", key) and re.fullmatch(r"L[0-9]{2}", row["lane"])
              and re.fullmatch(fr"{row['lane']}-P[0-9]{{2}}", row["stop"])
              and row_index[key]["source"] == "F11" and row_index[key]["name_group"] == row["clues"]["group"],
              "脱敏开发键或源开单引用不符")
        opened_s = row_index[key]["opened_s"]
        _need(0 <= opened_s < DAY and len(row["fit"]) == len(fleet)
              and all(value in (0, 1) for value in row["fit"]) and row["send"] == any(row["fit"]),
              "开单时钟或单票准入不符")
        opening = datetime.combine(anchor, time(tzinfo=TZ)) + timedelta(seconds=opened_s)
        carriers = []
        for i, unit in enumerate(row["units"], 1):
            _need(unit["id"] == f"{key}.{i}", "装具开发键不符")
            carriers.append(_unit(row, unit, tail["unloadPerUnitS"]))
        units.extend(carriers)
        templates.append(_template(row, carriers, opening))
    _pieces(pieces, index, _ids(units, "id"))
    dictionary = [dict(table=NAMES[name], field=column.name, category=column.category, unit=column.unit,
                       source=column.source, meaning=column.meaning)
                  for name, schema in SCHEMAS.items() for column in schema]
    out.mkdir(parents=True, exist_ok=False)
    counts = {name: _write(out, name, rows) for name, rows in (
        ("templates", templates), ("pieces", pieces), ("units", units),
        ("orders", map(_order_row, orders)), ("vehicles", fleet), ("dictionary", dictionary),
    )}
    with (out / "使用说明.md").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(_guide(manifest["run_id"], counts, windows, reasons, tail, support["development_seed"]))
    return dict(counts, prefix_orders=windows, check_unsent=sum(reasons.values()))


def _guide(run_id, counts, windows, reasons, tail, seed):
    count_text = "、".join(f"{days} 天 {n:,} 票" for days, n in windows.items())
    reason_text = "、".join(f"{code} {n:,}" for code, n in reasons.most_common())
    return f"""# LY-CONT 连续经营共用实验数据

输入批次 `{run_id}`。CSV 使用 UTF-8 BOM、逗号分隔。导入 Excel 时，开发键、时间文本列按文本导入，数量按表头和字典指定的原生单位读取。空白表示缺失、未知或该字段未适用，0 和 1 按字段定义读取。

| 表 | 数据行 | 关联键 |
| --- | ---: | --- |
| 票模板 | {counts['templates']:,} | `template_id` |
| 逐件拆分 | {counts['pieces']:,} | `template_id` + `piece_no` |
| 装具 | {counts['units']:,} | `unit_id`，用 `template_id` 关联票模板 |
| 到货路径 | {counts['orders']:,} | `order_id`，用 `template_id` 关联票模板 |
| 车源 | {counts['vehicles']:,} | `vehicle_source_id` |

到货路径按 `arrival_s`、`order_id` 排序，随机种子 {seed}。筛选 `in_7d`、`in_14d`、`in_30d` 可得到对应的时间前缀，{count_text}。首日保留原 F11 队列，按模板估计时分秒到场。后续基于历史日量波动抽日量、有放回抽取整票模板，模板可以重复出现。`opened_at` 始终是模板源记录的开单时刻，后续合成实例没有新实测开单时刻。各臂共享同窗需求，长度之间存在重叠。

`check_unsent=1` 筛选得原 CHECK 未发 {sum(reasons.values()):,} 票，`check_reason` 分布为 {reason_text}。`original_path` 为单票筛选前处置，`path` 为本版处置。`singleton_refusal` 标记原条件装具存在但本版全部车源均筛出。五种全厢长度分别列合同、外调、购位半厢三项准入，通过表示该票满足研究中的固定顺序单票摆放条件。实车安全、交接和外评履约需另行验证。

逐件重量和申报体积按均摊及先序余量生成。装具与单件尺寸、限压、禁旋转、名义工时均以条件模型为依据。TOTE 库存以实际封存的 `stock` 计量为准，装具表每行仍对应一个几何摆位模板。LOOSE 按列保留装具，每箱单独装车。两列运费为 F11 登记金额及仿真收入代理，研究未发票的仿真运输收入为零。强制隔离、外部移交均计入需求分母。

始发卸车名义时间按票给出。实际摆放的装车用时随装具在厢内的位置变化。从后门到装具中心的距离每开始 1 m，增加每循环 3 s。表中 `nominal_load_x0_s` 使用装具前缘 x=0 的参考位置，供比较及输入审查。目的地卸具代理为每个摆位 {tail['unloadPerUnitS']} s，另计每车 {tail['setupS']} s 准备及 {tail['receiptS']} s 签收工序。实测卸货工时留空。

各窗四臂的仿真时钟与实际摆位计时见 `逐票逐车/` 中的 `7_B0_orders.json`、`7_B0_trips.json` 等 12 对台账。票账 `id` 对应 `order_id`，票账 `trip` 对应同臂车账 `id`。`scan_s` 是仿真入库扫描完成时刻，`deadline_s` 为该时刻加 48 小时，`exit_s` 是模拟离场时刻。票账的 `load_start_s` 和 `load_end_s`、车账中 `plan.load_s` 和 `plan.placements` 记录本次仿真装车用时。`unload_s` 是车级目的地工时代理。企业实际扫描、到场、发车服务承诺、签收和卸货工时均缺失。

原生输入见 `原生输入/templates.json`、`原生输入/model.json`、`原生输入/pieces.json`、`原生输入/orders.json`。字段字典逐列给出来源、单位与含义。企业原始字段保留原始记录语义，按需换算单位或转写时区。计算、仿真生成、未知和混合字段按其逐列定义解读。本目录包含受控逐票衍生数据。
"""
