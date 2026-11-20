"""Order-only intake bound to a fixed warehouse snapshot and independent fleet."""

from copy import deepcopy
from datetime import timedelta
from io import BytesIO
import math, random
from src.loadagent.domain.fixed_warehouse import (
    default_profile,
    validate_profile,
    revision,
    GENERATOR,
)
from src.loadagent.application.realtime.calendar_plan import (
    normalize_plan,
    timestamp,
    read_plan,
    template_xlsx,
)

DYNAMIC_FLEET = "IMPORTED_WAREHOUSE_FLEET_V1"


def bind_dynamic_fleet(raw, profile):
    """Same warehouse, imported arrivals only; never compile the initial pool."""
    profile = validate_profile(profile)
    plan = normalize_plan(raw)
    if plan.get("business_policy"):
        raise ValueError("固定仓库动态车辆模式使用模拟计划V1，不混用V2业务政策")
    allowed = {lane["name"] for lane in profile["lanes"] if lane["enabled"]}
    if {event["lane"] for event in plan["events"]} - allowed:
        raise ValueError("计划包含未经营或已停用专线")
    if not any(e["kind"] == "VEHICLE_ARRIVAL" for e in plan["events"]):
        raise ValueError("动态车辆计划须填写车辆到场计划，不使用仓库初始车池")
    if not any(e["kind"] == "ORDER_ARRIVAL" for e in plan["events"]):
        raise ValueError("动态车辆计划须同时填写货物到场计划")
    for kind, field in (("ORDER_ARRIVAL", "order_id"), ("VEHICLE_ARRIVAL", "vehicle_id")):
        ids = [e["payload"][field] for e in plan["events"] if e["kind"] == kind]
        if len(ids) != len(set(ids)):
            raise ValueError("动态计划同类订单或车辆ID跨专线重复")
    plan["generation"] = {
        "kind": DYNAMIC_FLEET,
        "scope": "SIMULATION_ONLY",
        "warehouse_profile": profile,
        "warehouse_revision": revision(profile),
        "fleet_source": "IMPORTED_ARRIVALS_ONLY",
    }
    return plan


def read_dynamic_fleet(data, filename, profile):
    return bind_dynamic_fleet(read_plan(data, filename), profile)


def dynamic_fleet_template(profile):
    """Use the same workbook schema as the calendar runtime."""
    from openpyxl import load_workbook
    from src.loadagent.application.realtime.calendar_plan import VEHICLE_SPEC_COLUMNS

    profile = validate_profile(profile)
    wb = load_workbook(BytesIO(template_xlsx(simulation=True)))
    lane = next(l["name"] for l in profile["lanes"] if l["enabled"])
    for name in ("货物到场计划", "车辆到场计划"):
        sheet = wb[name]
        headers = [c.value for c in sheet[1]]
        sheet.cell(2, headers.index("专线") + 1).value = lane
    sheet = wb["车辆到场计划"]
    headers = [c.value for c in sheet[1]]
    for cn, value in zip(VEHICLE_SPEC_COLUMNS, (6.8, 2.45, 3.0, 10000)):
        sheet.cell(2, headers.index(cn) + 1).value = value
    notes = wb["填写说明"]
    notes.insert_rows(1, 4)
    for i, text in enumerate((
        "固定仓库动态车辆计划：仅使用本文件车辆，不叠加仓库初始车池；车辆按到场时间逐批可用。",
        "车厢内长米、车厢内宽米、车厢内高米、最大载重千克四项一起填写；全部留空使用参考车型规格。",
        "车型为费用参考车型，从下拉选择；自填尺寸与载重用于计算和三维，车费仍沿用该车型模拟参数，不代表真实报价。",
        "经营专线：" + "、".join(l["name"] for l in profile["lanes"] if l["enabled"]),
    ), 1):
        notes.cell(i, 1).value = text
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


def bind_orders(raw, profile):
    profile = validate_profile(profile)
    plan = normalize_plan(raw)
    allowed = {l["name"] for l in profile["lanes"] if l["enabled"]}
    if any(e["kind"] != "ORDER_ARRIVAL" for e in plan["events"]):
        raise ValueError("固定仓库只接收订单；请在仓库配置中维护车辆，不上传车辆到场计划")
    outside = sorted({e["lane"] for e in plan["events"]} - allowed)
    if outside:
        raise ValueError("订单包含未经营或已停用专线：" + "、".join(outside))
    plan["generation"] = {
        **plan.get("generation", {}),
        "kind": GENERATOR,
        "scope": "SIMULATION_ONLY",
        "warehouse_profile": profile,
        "warehouse_revision": revision(profile),
        "fleet_compiled": False,
    }
    return plan


def fleet_events(profile, start):
    return [
        {
            "event_id": "CONFIG-FLEET-" + l["lane_id"],
            "kind": "VEHICLE_ARRIVAL",
            "lane": l["name"],
            "at": timestamp(start).isoformat(),
            "source_sequence": -100 + i,
            "payload": {
                "vehicle_id": "CONFIG-" + l["lane_id"],
                "vehicle_type_id": profile["vehicle_type"],
                "count": l["vehicles"],
            },
        }
        for i, l in enumerate(profile["lanes"])
        if l["enabled"] and l["vehicles"] > 0
    ]


def compile_fleet(raw, start):
    gen = raw.get("generation", {})
    profile = validate_profile(gen.get("warehouse_profile"))
    if gen.get("warehouse_revision") != revision(profile):
        raise ValueError("仓库配置快照指纹不一致")
    plan = normalize_plan(raw)
    expected = fleet_events(profile, start)
    actual = [e for e in plan["events"] if e["kind"] == "VEHICLE_ARRIVAL"]
    signature = lambda rows: sorted(
        (
            e["event_id"],
            e["lane"],
            e["at"],
            e["payload"]["vehicle_id"],
            e["payload"]["vehicle_type_id"],
            e["payload"]["count"],
        )
        for e in rows
    )
    if gen.get("fleet_compiled"):
        if signature(actual) != signature(expected):
            raise ValueError("固定车池输入与配置快照不一致，未补造车辆")
        return plan
    if actual:
        raise ValueError("订单输入不得夹带车辆计划")
    bound = bind_orders(plan, profile)
    bound["events"] += expected
    bound["generation"]["fleet_compiled"] = True
    return normalize_plan(bound)


def generate_orders(
    *,
    start,
    duration_hours=24,
    vehicles_per_day=50,
    seed=11,
    operations=None,
    profile=None,
    cargo_mix="boxes",
):
    if cargo_mix not in {"boxes", "mixed_cylinders"}:
        raise ValueError("不支持的合成货形组合")
    if (
        isinstance(duration_hours, bool)
        or not isinstance(duration_hours, (int, float))
        or not math.isfinite(duration_hours)
        or not 0.5 <= duration_hours <= 648
    ):
        raise ValueError("时长须为0.5至648小时")
    if type(vehicles_per_day) is not int or not 1 <= vehicles_per_day <= 100:
        raise ValueError("货量基准须为1至100辆/日")
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("随机种子无效")
    equivalents = max(1, math.floor(duration_hours * vehicles_per_day / 24 + 0.5))
    if equivalents > 100:
        raise ValueError("单次货量最多100车当量，请缩短时长或降低货量基准，未截断")
    profile = validate_profile(profile or default_profile())
    lanes = [l for l in profile["lanes"] if l["enabled"]]
    pieces = equivalents * 8
    weight = sum(l["order_weight"] for l in lanes)
    quotas = [pieces * l["order_weight"] / weight for l in lanes]
    counts = [max(1, math.floor(q)) for q in quotas]
    while sum(counts) > pieces:
        counts[max(range(len(counts)), key=lambda i: counts[i] - quotas[i])] -= 1
    while sum(counts) < pieces:
        counts[max(range(len(counts)), key=lambda i: quotas[i] - counts[i])] += 1
    lower = timestamp(start)
    end = lower + timedelta(hours=duration_hours)
    horizon = max(1, duration_hours * 3600 - min(900, duration_hours * 360))
    rng = random.Random(seed)
    events = []
    for lane, total in zip(lanes, counts):
        remaining = total
        batches = []
        while remaining:
            qty = 1 if remaining % 2 else min(remaining, rng.choice([2, 4]))
            batches.append(qty)
            remaining -= qty
        for i, qty in enumerate(batches):
            at = lower + timedelta(
                seconds=int((i + rng.uniform(0.1, 0.9)) / len(batches) * horizon)
            )
            identity = f"ORD-{seed}-{lane['lane_id']}-{i + 1:03d}"
            events.append(
                {
                    "event_id": identity,
                    "kind": "ORDER_ARRIVAL",
                    "lane": lane["name"],
                    "at": at.isoformat(),
                    "payload": {
                        "order_id": identity,
                        "cargo_name": "合成专线大包装订单",
                        "quantity": qty,
                        "unit_length_m": 1.6,
                        "unit_width_m": 1.2,
                        "unit_height_m": 3.0,
                        "unit_weight_kg": 300,
                        "freight_currency": qty * 400,
                        "urgent": False,
                        "fragile": False,
                        "fresh": False,
                    },
                }
            )
    if cargo_mix == "mixed_cylinders":
        # Each lane receives explicit round loads as well as cartons. Quantity
        # and timing stay fixed; changed envelope volume is reported explicitly.
        for lane in lanes:
            own = [event for event in events if event["lane"] == lane["name"]]
            for event in own[::2]:
                event["payload"].update(
                    shape="圆柱体",
                    diameter_m=1.2,
                    unit_length_m=1.2,
                    unit_width_m=1.2,
                    dimension_source="synthetic",
                    cargo_name="合成竖直圆柱货物",
                    can_rotate=False,
                    can_stack=False,
                )
    raw = {
        "contract_version": "loadagent-calendar-plan-v1",
        "events": events,
        "operations": {
            "load_seconds": 30,
            "departure_seconds": 30,
            "rolling_matching_enabled": False,
            **(operations or {}),
        },
        "generation": {
            "scope": "SIMULATION_ONLY",
            "seed": seed,
            "vehicles_equivalent": equivalents,
            "vehicles_per_day": vehicles_per_day,
            "kind": GENERATOR,
        },
    }
    plan = bind_orders(raw, profile)
    if cargo_mix != "boxes":
        plan["generation"]["cargo_mix"] = cargo_mix
    from .precompute_driver import validate_support

    _, summary = validate_support(plan, lower, end)
    shape_warning = (
        "混合模式包含直径1.2米、高3米的竖直圆柱与原箱体；占位体积按实际生成汇总，未降低原发车门槛。"
        if cargo_mix == "mixed_cylinders"
        else "尺寸为标准大包装单元。"
    )
    return {
        "plan": plan,
        "start": lower.isoformat(),
        "end": end.isoformat(),
        "summary_checked": summary,
        "warehouse_profile": {**profile, "revision": revision(profile)},
        "summary": {
            **summary,
            "cargo_pieces": pieces,
            "cargo_volume_m3": round(
                sum(
                    e["payload"]["unit_volume_m3"] * e["payload"]["quantity"]
                    for e in plan["events"]
                ),
                2,
            ),
            "cylinder_pieces": sum(
                e["payload"]["quantity"]
                for e in plan["events"]
                if e["payload"].get("shape") == "圆柱体"
            ),
            "vehicles_equivalent": equivalents,
            "order_events": len(events),
            "events": len(events),
            "initial_fleet": summary["physical_vehicles"],
            "enabled_lanes": len(lanes),
        },
        "warnings": [
            "仅生成经营专线订单；初始运力由固定仓库配置提供，订单不会自动产生车辆。",
            "货量按车当量分配，不保证实际发出同样车数；缺车或货量不足会保持待配。",
            "订单数量与到场节奏为合成测试，运费400元/件仅为模拟参数。" + shape_warning,
        ],
    }


def read_orders(data, filename, profile):
    if filename.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        # Keep the existing ZIP expansion limit before loading an editable workbook.
        from zipfile import ZipFile

        with ZipFile(BytesIO(data)) as zipped:
            if sum(f.file_size for f in zipped.infolist()) > 64 * 1024 * 1024:
                raise ValueError("Excel解压后超过64MiB")
        wb = load_workbook(BytesIO(data), data_only=False)
        if "车辆到场计划" in wb:
            if any(
                any(v is not None for v in row)
                for row in wb["车辆到场计划"].iter_rows(min_row=2, values_only=True)
            ):
                raise ValueError("固定仓库订单模板不接收车辆行，请在仓库配置维护车池")
        else:
            wb.create_sheet("车辆到场计划").append(["车辆ID", "专线", "到场时间", "车型", "数量"])
        stream = BytesIO()
        wb.save(stream)
        data = stream.getvalue()
    return bind_orders(read_plan(data, filename), profile)


def order_template(profile):
    from openpyxl import load_workbook

    profile = validate_profile(profile)
    wb = load_workbook(BytesIO(template_xlsx(simulation=True)))
    wb.remove(wb["车辆到场计划"])
    notes = wb["填写说明"]
    notes.delete_rows(1, notes.max_row)
    for text in [
        "固定仓库订单模板：只填写货物到场计划。车辆来自仓库配置，不需要车辆表。",
        "保留货物列名，示例可直接上传预览，填自己的订单前替换或删除示例。",
        "经营专线：" + "、".join(l["name"] for l in profile["lanes"] if l["enabled"]),
        "时间为完整北京时间；尺寸为单件米数、重量为单件千克、数量为正整数。",
        "模拟运费元是整批运费，不是每件单价；不填不保证满足模拟收益门槛。",
        "默认整票同车，禁止自动拆单；单车不够时换可用车型或整票待配。多票兼容订单可以合装。",
        "非经营/停用专线及夹带车辆行会阻断导入，不会静默丢单。",
        "上传只预览，核对后才计算；缺车保持待配，历史仅主动保存。",
    ]:
        notes.append([text])
    sheet = wb["货物到场计划"]
    headers = [c.value for c in sheet[1]]
    sheet.cell(2, headers.index("专线") + 1).value = next(
        l["name"] for l in profile["lanes"] if l["enabled"]
    )
    for column in ["货物形状", "直径米", "尺寸来源"]:
        sheet.cell(1, len(headers) + 1).value = column
        headers.append(column)
    example = {key: sheet.cell(2, index + 1).value for index, key in enumerate(headers)}
    example.update(
        {
            "货物ID": "CYLINDER-EXAMPLE",
            "货物名称": "圆柱模板示例（合成，使用前替换）",
            "货物形状": "圆柱体",
            "直径米": 0.6,
            "长度米": None,
            "宽度米": None,
            "高度米": 0.9,
            "单件重量千克": 180,
            "数量": 2,
            "允许旋转": "否",
            "允许堆叠": "否",
            "尺寸来源": "synthetic",
            "模拟运费元": 800,
        }
    )
    sheet.append([example.get(key) for key in headers])
    for text in [
        "圆柱：货物形状填圆柱体，直径米及高度米必须为正数；长度/宽度留空或均等于直径。",
        "圆柱只支持竖直落地，允许旋转、允许堆叠须填否或留空；不接受横放、缩小占位或上方承载。",
        "尺寸来源：measured=实测、declared=录入声明、synthetic=合成；空值按声明，不能当作实测。",
        "圆柱占位为D×D×H，外形体积为πD²H/4；不声称精确圆形交错排布或现场固定已完成。",
    ]:
        notes.append([text])
    from openpyxl.worksheet.datavalidation import DataValidation

    for column, values in [
        ("货物形状", "长方体,圆柱体"),
        ("尺寸来源", "measured,declared,synthetic"),
    ]:
        rule = DataValidation(type="list", formula1='"' + values + '"', allow_blank=True)
        sheet.add_data_validation(rule)
        letter = sheet.cell(1, headers.index(column) + 1).column_letter
        rule.add(f"{letter}2:{letter}10001")
    for rule in sheet.data_validations.dataValidation:
        if "专线" in headers and str(rule.sqref).startswith(
            sheet.cell(1, headers.index("专线") + 1).column_letter
        ):
            rule.formula1 = (
                '"' + ",".join(l["name"] for l in profile["lanes"] if l["enabled"]) + '"'
            )
    stream = BytesIO()
    wb.save(stream)
    return stream.getvalue()
