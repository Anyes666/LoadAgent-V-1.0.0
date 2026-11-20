"""Calendar plan contract. No date rebasing; naive Excel timestamps mean UTC+08:00."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile, BadZipFile
import json
import math

from src.loadagent.application.dispatch.contracts import load_lane_fixture, WHOLE_ORDER_POLICY
from src.loadagent.application.simulation.yard_runtime import LANE_BAYS
from src.loadagent.domain.business_contract import audit_business_contract
from .calendar_business import (
    VERSION as BUSINESS_VERSION,
    POLICY,
    ORDER_COLUMNS,
    VEHICLE_COLUMNS,
    normalize_business,
)

LOCAL_TZ = timezone(timedelta(hours=8))
VERSION = "loadagent-calendar-plan-v1"
LANES = {name: lane_id for _, lane_id, name in LANE_BAYS}
TYPES = {row["vehicle_type_id"] for row in load_lane_fixture()["vehicle_types"]}
MAX_EVENTS = 10000
VEHICLE_SPEC_VERSION = "loadagent-vehicle-spec-v1"
VEHICLE_SPEC_COLUMNS = {
    "车厢内长米": "inner_length_m",
    "车厢内宽米": "inner_width_m",
    "车厢内高米": "inner_height_m",
    "最大载重千克": "max_weight_kg",
}


def normalize_vehicle(payload):
    """Keep reference pricing, but isolate each imported capacity specification."""
    base = payload.get("base_vehicle_type_id", payload.get("vehicle_type_id"))
    if base not in TYPES:
        raise ValueError("参考车型不在当前后端配置中")
    spec = payload.get("vehicle_spec")
    if spec is None:
        if payload.get("vehicle_type_id") != base:
            raise ValueError("自定义车型缺少车辆规格")
        return
    if not isinstance(spec, dict) or set(spec) != {"schema", *VEHICLE_SPEC_COLUMNS.values()}:
        raise ValueError("车辆规格须完整填写车厢内长、内宽、内高和最大载重")
    if spec["schema"] != VEHICLE_SPEC_VERSION:
        raise ValueError("车辆规格版本不支持")
    normalized = {"schema": VEHICLE_SPEC_VERSION}
    for field in VEHICLE_SPEC_COLUMNS.values():
        normalized[field] = _positive(spec[field], field)
    volume = math.prod(normalized[k] for k in ("inner_length_m", "inner_width_m", "inner_height_m"))
    if (not math.isfinite(volume) or volume <= 0
        or any(not math.isfinite(normalized[k] * 100) for k in ("inner_length_m", "inner_width_m", "inner_height_m"))
        or not math.isfinite(volume / normalized["max_weight_kg"] * 1000)):
        raise ValueError("车辆容量超出有限计算范围")
    identity = sha256(json.dumps([base, normalized], sort_keys=True).encode()).hexdigest()[:20]
    type_id = "SPEC-" + identity
    if payload.get("vehicle_type_id") not in {base, type_id}:
        raise ValueError("车辆规格与车型标识不一致")
    payload.update(vehicle_spec=normalized, base_vehicle_type_id=base, vehicle_type_id=type_id)


def vehicle_profiles(events):
    """Rebuild immutable specs from saved input, without changing availability."""
    profiles = {v["vehicle_type_id"]: deepcopy(v) for v in load_lane_fixture()["vehicle_types"]}
    for event in events:
        if event.get("kind") != "VEHICLE_ARRIVAL" or not event.get("payload", {}).get("vehicle_spec"):
            continue
        p = deepcopy(event["payload"])
        normalize_vehicle(p)
        spec = p["vehicle_spec"]
        row = deepcopy(profiles[p["base_vehicle_type_id"]])
        volume = math.prod(spec[k] for k in ("inner_length_m", "inner_width_m", "inner_height_m"))
        row.update(
            vehicle_type_id=p["vehicle_type_id"],
            vehicle_type=p["base_vehicle_type_id"] + "（导入规格）",
            inner_length_cm=spec["inner_length_m"] * 100,
            inner_width_cm=spec["inner_width_m"] * 100,
            inner_height_cm=spec["inner_height_m"] * 100,
            max_weight_kg=spec["max_weight_kg"],
            volume_m3=volume,
            density_ratio=volume / (spec["max_weight_kg"] / 1000),
        )
        profiles[p["vehicle_type_id"]] = row
    return profiles


def timestamp(value) -> datetime:
    if not isinstance(value, datetime):
        text = str(value or "").strip()
        if "T" not in text and " " not in text:
            raise ValueError("到场时间必须包含完整日期和时间，不能只填时刻")
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=LOCAL_TZ)
    return value.astimezone(LOCAL_TZ)


def _positive(value, label, integer=False):
    if isinstance(value, bool):
        raise ValueError(f"{label}必须是正数")
    number = float(value)
    if not math.isfinite(number) or number <= 0 or (integer and not number.is_integer()):
        raise ValueError(f"{label}必须是正数" + ("整数" if integer else ""))
    return int(number) if integer else number


def normalize_plan(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("计划必须为JSON对象")
    business = raw.get("contract_version") == BUSINESS_VERSION
    if raw.get("order_transport_policy", WHOLE_ORDER_POLICY) != WHOLE_ORDER_POLICY:
        raise ValueError("新计划必须整单同车，不能启用自动拆单模式")
    if raw.get("contract_version") not in {VERSION, BUSINESS_VERSION, "realtime-plan-v1"}:
        raise ValueError("计划版本不支持；请使用窗口下载的实时计划模板")
    if business and raw.get("business_contract") is not None:
        raise ValueError("V2精确48h规则不能同时套用旧按日business_contract")
    if business and raw.get("business_policy", POLICY) != POLICY:
        raise ValueError("V2业务政策与批准的48h/3000元规则不一致")
    rows = raw.get("events")
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_EVENTS:
        raise ValueError(f"计划必须包含 1–{MAX_EVENTS} 条到场事件")
    events, ids, keys, entities = [], set(), set(), set()
    for index, row in enumerate(rows, 1):
        try:
            event_id = str(row.get("event_id") or "").strip()
            key = str(row.get("idempotency_key") or event_id).strip()
            if not event_id or len(event_id) > 150 or event_id in ids or key in keys:
                raise ValueError("事件编号或幂等键为空、过长或重复")
            kind = row.get("kind")
            if kind not in {"ORDER_ARRIVAL", "VEHICLE_ARRIVAL"}:
                raise ValueError("只允许订单到场、车辆到场输入")
            at = timestamp(row.get("at"))
            payload = deepcopy(row.get("payload") or {})
            lane = (
                row.get("lane")
                or payload.get("lane")
                or payload.get("destination")
                or raw.get("lane_id")
            )
            lane = next((name for name, lid in LANES.items() if lid == lane), lane)
            if not business and lane not in LANES:
                raise ValueError("专线必须是：" + "、".join(LANES))
            if kind == "ORDER_ARRIVAL":
                if payload.get("allow_split") or payload.get("allow_order_split"):
                    raise ValueError("当前产品禁止自动拆单，整票货物必须同车")
                entity = str(payload.get("order_id") or "").strip()
                payload["order_id"] = entity
                payload["destination"] = lane
                payload["quantity"] = _positive(payload.get("quantity"), "数量", True)
                from src.loadagent.domain.cargo_geometry import normalize_geometry

                normalize_geometry(payload)
                for field in ("unit_length_m", "unit_width_m", "unit_height_m", "unit_weight_kg"):
                    payload[field] = _positive(payload.get(field), field)
                payload["unit_volume_m3"] = (
                    payload["unit_length_m"] * payload["unit_width_m"] * payload["unit_height_m"]
                )
                for field in ("urgent", "fragile", "fresh"):
                    if field in payload and not isinstance(payload[field], bool):
                        raise ValueError(f"{field}必须是布尔值")
                payload["max_delay_days"] = (
                    0 if payload.get("urgent") or payload.get("fresh") else 1
                )
            else:
                entity = str(payload.get("vehicle_id") or event_id).strip()
                normalize_vehicle(payload)
                payload["vehicle_id"] = entity
                payload["count"] = _positive(payload.get("count", 1), "车辆数量", True)
            if business:
                payload.setdefault("transport_lane", lane)
                lane = normalize_business(payload, kind, at)
                if kind == "ORDER_ARRIVAL":
                    payload["destination"] = lane
            if "economic_evidence" in payload:
                from src.loadagent.domain.realtime_economics import validate_economic_evidence

                payload["economic_evidence"] = validate_economic_evidence(
                    payload["economic_evidence"], prefix=f"economic_evidence_{index}"
                )
            identity = (kind, lane, entity)
            if not entity or identity in entities:
                raise ValueError("订单或车辆编号为空或重复")
            if not business and payload.get("freight_currency") is not None:
                payload["freight_currency"] = _positive(payload["freight_currency"], "订单运费")
            # Keep the original text for review/audit; scheduling uses the same instant.
            events.append(
                {
                    "event_id": event_id,
                    "idempotency_key": key,
                    "kind": kind,
                    "at": at.isoformat(),
                    "original_at": str(row.get("original_at", row.get("at"))),
                    "lane": lane,
                    "payload": payload,
                    "source_sequence": int(row.get("source_sequence", index)),
                }
            )
            ids.add(event_id)
            keys.add(key)
            entities.add(identity)
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise ValueError(f"第 {index} 条：{exc}") from exc
    events.sort(key=lambda e: (timestamp(e["at"]), e["source_sequence"]))
    result = {
        "contract_version": BUSINESS_VERSION if business else VERSION,
        "timezone": "UTC+08:00",
        "events": events,
        "order_transport_policy": WHOLE_ORDER_POLICY,
    }
    if business:
        result["business_policy"] = deepcopy(POLICY)
        unit_ids = set()
        for row in events:
            if row["kind"] != "ORDER_ARRIVAL":
                continue
            for cid in row["payload"]["cargo_ids"]:
                key = (row["lane"], cid)
                if key in unit_ids:
                    raise ValueError("同目的网点存在重复货物单元ID")
                unit_ids.add(key)
    if "generation" in raw:
        metadata = raw["generation"]
        if not isinstance(metadata, dict) or metadata.get("scope") != "SIMULATION_ONLY":
            raise ValueError("generation必须是SIMULATION_ONLY生成审计信息")
        try:
            encoded = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError) as exc:
            raise ValueError("generation必须是有限JSON数据") from exc
        if len(encoded.encode("utf-8")) > 16384:
            raise ValueError("generation审计信息超过16KB")
        result["generation"] = deepcopy(metadata)
    contract = raw.get("business_contract")
    if contract is not None:
        if not isinstance(contract, dict):
            raise ValueError("business_contract?????")
        audit = audit_business_contract(contract)
        if audit.get("issues"):
            raise ValueError("business_contract?????" + str(audit["issues"]))
        if contract["pooling"]["allow_order_split"]:
            raise ValueError("当前产品禁止自动拆单，旧允许拆单合同不能用于新计划")
        result["business_contract"] = deepcopy(contract)
    # Historical observations are advisory-only input for the rolling shadow
    # model. Preserve them without allowing them to become calendar events.
    history = raw.get("forecast_history")
    if history is not None:
        if not isinstance(history, dict) or any(
            not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows)
            for rows in history.values()
        ):
            raise ValueError("forecast_history?????????????")
        result["forecast_history"] = deepcopy(history)
    if "operations" in raw:
        from .calendar_operations import operation_settings

        result["operations"] = operation_settings(raw["operations"])
    if 'accounting' in raw:
        if not business:
            raise ValueError('accounting_requires_calendar_business_v2')
        from .calendar_business_ledger import normalize_accounting

        result['accounting'] = normalize_accounting(raw['accounting'])
        if any(not e['payload']['business'].get('quote_ref') for e in events if e['kind'] == 'VEHICLE_ARRIVAL'):
            raise ValueError('accounting_requires_per_trip_quote_reference')
        if result['accounting']['schema'] == 'loadagent-business-ledger-v2':
            from .calendar_resource_ledger import validate_accounting_resources

            validate_accounting_resources(result['accounting'],result.get('operations',{}),{e['lane'] for e in events})
    if (result.get('operations') or {}).get('resource_profile'):
        from .calendar_resources import resource_requirements

        for lane in {e['lane'] for e in events}:
            resource_requirements(result['operations'],lane)
    return result


def read_plan(raw: bytes, filename: str) -> dict:
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("计划文件不能超过 8 MB")
    if filename.lower().endswith(".json"):
        return normalize_plan(json.loads(raw.decode("utf-8-sig")))
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("请导入 JSON 或 Excel .xlsx 计划")
    with ZipFile(BytesIO(raw)) as archive:
        if sum(info.file_size for info in archive.infolist()) > 64 * 1024 * 1024:
            raise ValueError("Excel 解压后超过 64 MB 限制")
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=False)
    events = []
    version = VERSION
    try:
        if "计划设置" in workbook.sheetnames:
            versions = [
                row[1]
                for row in workbook["计划设置"].iter_rows(values_only=True)
                if len(row) >= 2 and row[0] == "contract_version"
            ]
            if len(versions) != 1:
                raise ValueError("计划设置必须包含唯一contract_version")
            version = versions[0]
            if version != BUSINESS_VERSION:
                raise ValueError("计划设置中的contract_version不支持")
        for sheet, kind in (("货物到场计划", "ORDER_ARRIVAL"), ("车辆到场计划", "VEHICLE_ARRIVAL")):
            if sheet not in workbook.sheetnames:
                raise ValueError(f"缺少工作表：{sheet}")
            rows = workbook[sheet].iter_rows(values_only=True)
            headers = next(rows, ())
            if len(set(headers)) != len(headers):
                raise ValueError(f"{sheet}存在重复列名")
            for number, values in enumerate(rows, 2):
                if not any(value is not None for value in values):
                    continue
                if len(events) >= MAX_EVENTS:
                    raise ValueError("计划行数超过限制")
                row = dict(zip(headers, values))
                if any(isinstance(v, str) and v.startswith("=") for v in values):
                    raise ValueError(f"{sheet}第{number}行：请将公式转换为明确数值后导入")
                if kind == "ORDER_ARRIVAL":
                    payload = {
                        "order_id": row.get("货物ID"),
                        "cargo_name": row.get("货物名称"),
                        "waybill_no": row.get("运单号"),
                        "quantity": row.get("数量"),
                        "unit_length_m": row.get("长度米"),
                        "unit_width_m": row.get("宽度米"),
                        "unit_height_m": row.get("高度米"),
                        "unit_weight_kg": row.get("单件重量千克"),
                    }
                    if version != BUSINESS_VERSION and row.get("模拟运费元") is not None:
                        payload["freight_currency"] = row["模拟运费元"]
                    for cn, key in (
                        ("货物形状", "shape"),
                        ("直径米", "diameter_m"),
                        ("尺寸来源", "dimension_source"),
                    ):
                        if row.get(cn) is not None:
                            payload[key] = row[cn]
                    for cn, key in (("易碎", "fragile"), ("紧急", "urgent")):
                        if row.get(cn) not in (None, "是", "否"):
                            raise ValueError(f"{sheet}第{number}行：{cn}只能为是或否")
                        payload[key] = row.get(cn) == "是"
                    identity = row.get("货物ID")
                else:
                    payload = {
                        "vehicle_id": row.get("车辆ID"),
                        "vehicle_type_id": row.get("车型"),
                        "count": row.get("数量") if row.get("数量") is not None else 1,
                    }
                    if any(row.get(cn) is not None for cn in VEHICLE_SPEC_COLUMNS):
                        payload["vehicle_spec"] = {
                            "schema": VEHICLE_SPEC_VERSION,
                            **{key: row.get(cn) for cn, key in VEHICLE_SPEC_COLUMNS.items()},
                        }
                    identity = row.get("车辆ID")
                extension_columns = ORDER_COLUMNS if kind == "ORDER_ARRIVAL" else VEHICLE_COLUMNS
                if version == BUSINESS_VERSION:
                    payload.update(
                        {
                            key: row.get(cn)
                            for cn, key in extension_columns.items()
                            if row.get(cn) is not None
                        }
                    )
                # These columns already exist in the template; pass through the existing
                # JSON constraint contract without changing any geometry/solver semantics.
                constraint_columns = {
                    "承压状态": "load_bearing_status",
                    "支撑状态": "support_status",
                }
                boolean_constraints = {
                    "允许堆叠": "can_stack",
                    "允许旋转": "can_rotate",
                    "朝向约束已知": "orientation_constraints_known",
                }
                if kind != "ORDER_ARRIVAL":
                    constraint_columns, boolean_constraints = {}, {}
                for cn, key in constraint_columns.items():
                    if row.get(cn) is not None:
                        payload[key] = row[cn]
                for cn, key in boolean_constraints.items():
                    if row.get(cn) is not None:
                        if row[cn] not in ("是", "否"):
                            raise ValueError(f"{sheet}第{number}行：{cn}只能为是或否")
                        payload[key] = row[cn] == "是"
                allowed_extensions = set(constraint_columns) | set(boolean_constraints)
                if kind == "VEHICLE_ARRIVAL":
                    allowed_extensions |= set(VEHICLE_SPEC_COLUMNS)
                if kind == "ORDER_ARRIVAL":
                    allowed_extensions |= {"货物形状", "直径米", "尺寸来源"}
                if version == BUSINESS_VERSION:
                    allowed_extensions |= set(extension_columns)
                # Never silently discard financial/deadline fields from the older XLSX contract.
                unsupported = [
                    name
                    for name in row
                    if name
                    not in {
                        "货物ID",
                        "货物名称",
                        "运单号",
                        "数量",
                        "长度米",
                        "宽度米",
                        "高度米",
                        "单件重量千克",
                        "易碎",
                        "紧急",
                        "车辆ID",
                        "车型",
                        "专线",
                        "到场时间",
                    }
                    and name not in allowed_extensions
                    and row[name] is not None
                ]
                unsupported = [
                    name
                    for name in unsupported
                    if not (kind == "ORDER_ARRIVAL" and name == "模拟运费元")
                ]
                if unsupported:
                    raise ValueError(
                        "旧计划包含本窗口尚不支持的字段："
                        + "、".join(unsupported)
                        + "。请使用实时模板；旧回放导入器仍保留。"
                    )
                events.append(
                    {
                        "event_id": f"{kind}-{identity}",
                        "kind": kind,
                        "at": row.get("到场时间"),
                        "lane": row.get("专线"),
                        "payload": payload,
                    }
                )
    finally:
        workbook.close()
    return normalize_plan({"contract_version": version, "events": events})


def plan_identity(plan: dict) -> str:
    return sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def template_xlsx(*, business=False, simulation=False) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    workbook = Workbook()
    notes = workbook.active
    notes.title = "填写说明"
    for text in (
        "真实日历发射计划；时间为北京时间 UTC+08:00，不平移日期、不加速。",
        "在两张到场计划表中填写完整日期和时间（例如 2026-10-01 08:30:00），空行不发送。",
        (
            "V2：起点临沂；到场为入库扫描，截止默认入库+48h；一票一笔总运费、一车一笔含司机油费高速的车费。"
            if business
            else "旧计划中的成本、时限等扩展字段不在此模板中；不允许静默忽略这些字段。"
        ),
        (
            "V2：必须填写实际目的网点；金额依据填CONFIRMED/RECORDED/SIMULATED/UNKNOWN。未知/模拟金额不批准3000元门槛。"
            if business
            else "车型与经济参数沿用仿真配置，不是企业标定；该窗口不控制现场设备。"
        ),
        "暂停、关机期间错过的计划不会补发。恢复后请查看已错过记录。",
    ):
        notes.append([text])
    if simulation:
        notes.delete_rows(1, notes.max_row)
        for text in (
            "模拟计划模板：含1批货、1辆车的示例，示例可直接上传预览；填写自己的计划前请替换或删除示例行。",
            "保留货物到场计划、车辆到场计划两张工作表及列名；每行是一批同尺寸货或一组同车型车辆，空行忽略。",
            "到场时间填写完整北京时间，如2026-10-25 08:30:00；不是装完或离场时间。",
            "货物必填：货物ID、专线、到场时间、长度米、宽度米、高度米、单件重量千克、数量。尺寸单位米、重量千克；数量为物理件数。",
            "车辆必填：车辆ID、专线、到场时间、车型、数量。货物与车辆的专线须一致；专线与车型可从单元格下拉选择。",
            "货物ID、车辆ID在各自表内必须唯一；数量为正整数，尺寸和重量为正数。公式请转成数值。",
            "模拟运费元为整批总运费，可选，仅供明确的合成测试；不是每件单价，不代表企业实际报价。车型及车费沿用当前模拟配置。",
            "易碎、紧急、允许堆叠、允许旋转等填是/否；不清楚的约束留空，不将未知自动视为已核验安全。",
            "上传后只做校验与预览；确认观察结束应晚于最后到场并留出装载时间，再手动开始计算。观察终点不强制清场。",
            "普通测试不自动加入本地历史；需要保留结果时主动点击保存到历史。模板示例是合成数据。",
        ):
            notes.append([text])
        for row in notes:
            row[0].alignment = Alignment(wrap_text=True, vertical="top")
            notes.row_dimensions[row[0].row].height = max(
                32, math.ceil(len(str(row[0].value)) / 50) * 16 + 8
            )
    if business:
        notes.append(
            [
                "每行货物单元共享所填单件尺寸重量；异构整票不能简单平均。本模板不生成异形几何，不作为现场放行。"
            ]
        )
        notes.append(
            [
                "V2同实际目的网点单独配载；低收益临近48h按既定时效例外记录发车，未知费用/不安全方案仍阻断。"
            ]
        )
        settings = workbook.create_sheet("计划设置")
        settings.append(["contract_version", BUSINESS_VERSION])
    notes.column_dimensions["A"].width = 115
    for name, headers in (
        (
            "\u8d27\u7269\u5230\u573a\u8ba1\u5212",
            [
                "\u8d27\u7269ID",
                "\u8d27\u7269\u540d\u79f0",
                "\u8fd0\u5355\u53f7",
                "\u4e13\u7ebf",
                "\u5230\u573a\u65f6\u95f4",
                "\u957f\u5ea6\u7c73",
                "\u5bbd\u5ea6\u7c73",
                "\u9ad8\u5ea6\u7c73",
                "\u5355\u4ef6\u91cd\u91cf\u5343\u514b",
                "\u6570\u91cf",
                "\u6613\u788e",
                "\u7d27\u6025",
                "\u627f\u538b\u72b6\u6001",
                "\u5141\u8bb8\u5806\u53e0",
                "\u5141\u8bb8\u65cb\u8f6c",
                "\u652f\u6491\u72b6\u6001",
                "\u671d\u5411\u7ea6\u675f\u5df2\u77e5",
            ],
        ),
        ("车辆到场计划", ["车辆ID", "专线", "到场时间", "车型", "数量"]),
    ):
        if business:
            headers = headers + list(ORDER_COLUMNS if name == "货物到场计划" else VEHICLE_COLUMNS)
        if simulation and name == "货物到场计划":
            headers = headers + ["模拟运费元"]
        if name == "车辆到场计划":
            headers = headers + list(VEHICLE_SPEC_COLUMNS)
        sheet = workbook.create_sheet(name)
        sheet.append(headers)
        if simulation:
            sample_at = datetime.combine(
                datetime.now(LOCAL_TZ).date() + timedelta(days=1),
                datetime.min.time(),
                tzinfo=LOCAL_TZ,
            ) + timedelta(hours=8)
            sample = (
                {
                    "货物ID": "SAMPLE-O1",
                    "货物名称": "合成标准大包装单元",
                    "专线": "北京",
                    "到场时间": sample_at.replace(tzinfo=None),
                    "长度米": 1.6,
                    "宽度米": 1.2,
                    "高度米": 3.0,
                    "单件重量千克": 300,
                    "数量": 8,
                    "模拟运费元": 3200,
                }
                if name == "货物到场计划"
                else {
                    "车辆ID": "SAMPLE-V1",
                    "专线": "北京",
                    "到场时间": (sample_at + timedelta(minutes=10)).replace(tzinfo=None),
                    "车型": "6.8米",
                    "数量": 1,
                }
            )
            sheet.append([sample.get(h) for h in headers])
        sheet.freeze_panes = "A2"
        for cell in sheet[1]:
            cell.font = Font(name="Arial", bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="17334F")
            sheet.column_dimensions[cell.column_letter].width = (
                21 if cell.value != "到场时间" else 27
            )
        date_col = headers.index("到场时间") + 1
        for i in range(2, 102):
            sheet.cell(i, date_col).number_format = "yyyy-mm-dd hh:mm:ss"
        for label, choices in (
            ("\u4e13\u7ebf", list(LANES)),
            ("\u8f66\u578b", sorted(TYPES)),
            ("\u6613\u788e", ["\u662f", "\u5426"]),
            ("\u7d27\u6025", ["\u662f", "\u5426"]),
            ("\u5141\u8bb8\u5806\u53e0", ["\u662f", "\u5426"]),
            ("\u5141\u8bb8\u65cb\u8f6c", ["\u662f", "\u5426"]),
            ("\u671d\u5411\u7ea6\u675f\u5df2\u77e5", ["\u662f", "\u5426"]),
        ):
            if label in headers and not (business and label == "专线"):
                rule = DataValidation(
                    type="list", formula1='"' + ",".join(choices) + '"', allow_blank=True
                )
                sheet.add_data_validation(rule)
                letter = sheet.cell(1, headers.index(label) + 1).column_letter
                rule.add(f"{letter}2:{letter}10001")
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()
