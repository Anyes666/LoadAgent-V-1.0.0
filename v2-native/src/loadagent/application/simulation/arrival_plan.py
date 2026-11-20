"""Strict XLSX arrival-plan import for deterministic simulation events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import math
import random
from typing import Any
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils.exceptions import InvalidFileException

from src.loadagent.application.dispatch.capacity_revenue_optimizer import (
    MAX_SCALED_VALUE,
    VOLUME_SCALE,
    WEIGHT_SCALE,
)
from src.loadagent.domain.operational_contracts import (
    MoneyAmount,
    ValueStatus,
    canonical_sha256,
)
from src.loadagent.domain.warehouse_events import (
    WarehouseEvent,
    warehouse_event_stream_sha256,
)


ARRIVAL_PLAN_CONTRACT_VERSION = "loadagent-arrival-plan-v3"
_TZ = timezone(timedelta(hours=8))
LANE_NAMES = ("北京", "上海", "河南", "哈尔滨", "沈阳", "长春", "兰州")
VEHICLE_TYPE_IDS = ("6.8米", "9.6米", "13.75米", "17.5米")
CARGO_SHEET_FIELDS = (
    "货物ID",
    "运单号",
    "货物名称",
    "专线",
    "到场时间",
    "长度米",
    "宽度米",
    "高度米",
    "单件重量千克",
    "数量",
    "类别",
    "包装",
    "易碎",
    "紧急",
    "最晚发车时间",
    "预计收入元",
    "货物车辆等待成本状态",
    "货物车辆等待成本元",
    "货物车辆等待成本证据SHA256",
    "延误违约成本状态",
    "延误违约成本元",
    "延误违约成本证据SHA256",
    "临时用车成本状态",
    "临时用车成本元",
    "临时用车成本证据SHA256",
    "装卸返工成本状态",
    "装卸返工成本元",
    "装卸返工成本证据SHA256",
    "场站积压成本状态",
    "场站积压成本元",
    "场站积压成本证据SHA256",
)
VEHICLE_SHEET_FIELDS = (
    "车辆ID",
    "专线",
    "到场时间",
    "车型",
    "预计成本元",
    "返程模式",
    "返程线路ID",
    "返程货源概率",
    "返程预计收入元",
    "成本口径",
    "返程增量成本元",
    "返程概率证据SHA256",
    "返程定价证据SHA256",
    "返程成本证据SHA256",
)
RETURN_MODES = ("NONE", "EXPECTED_BACKHAUL", "CONFIRMED_RETURN_LOAD")
COST_SCOPES = ("OUTBOUND_ONLY", "ROUND_TRIP")
_COST_STATUS_VALUES = tuple(status.value for status in ValueStatus)
_CARGO_COST_FIELDS = (
    (
        "cargo_and_vehicle_waiting_cost",
        "货物车辆等待成本状态",
        "货物车辆等待成本元",
        "货物车辆等待成本证据SHA256",
    ),
    (
        "delay_and_breach_cost",
        "延误违约成本状态",
        "延误违约成本元",
        "延误违约成本证据SHA256",
    ),
    (
        "temporary_vehicle_cost",
        "临时用车成本状态",
        "临时用车成本元",
        "临时用车成本证据SHA256",
    ),
    (
        "loading_and_rehandling_cost",
        "装卸返工成本状态",
        "装卸返工成本元",
        "装卸返工成本证据SHA256",
    ),
    (
        "terminal_backlog_cost",
        "场站积压成本状态",
        "场站积压成本元",
        "场站积压成本证据SHA256",
    ),
)
_BOOLEAN_VALUES = {"是", "否", "true", "false", "yes", "no", "1", "0"}


@dataclass(frozen=True)
class ArrivalPlanImportResult:
    valid: bool
    errors: tuple[dict[str, Any], ...]
    events: tuple[WarehouseEvent, ...]
    plan_version_id: str
    original_xlsx_sha256: str
    normalized_events_sha256: str
    execution_scope: str = "SIMULATION"
    external_writeback_count: int = 0
    production_release_allowed: bool = False


@dataclass(frozen=True)
class FrozenArrivalPlan:
    status: str
    plan_version_id: str
    original_xlsx_sha256: str
    normalized_events_sha256: str
    frozen_at: str
    events: tuple[WarehouseEvent, ...]
    manifest_sha256: str
    execution_scope: str = "SIMULATION"
    external_writeback_count: int = 0
    production_release_allowed: bool = False


@dataclass(frozen=True)
class SimulationRunBinding:
    simulation_run_id: str
    plan_version_id: str
    plan_manifest_sha256: str
    seed: int
    config_sha256: str
    algorithm_version: str
    rules_version: str
    binding_sha256: str
    execution_scope: str = "SIMULATION"
    external_writeback_count: int = 0
    production_release_allowed: bool = False


def _invalid_result(raw: bytes, errors: list[dict[str, Any]]) -> ArrivalPlanImportResult:
    return ArrivalPlanImportResult(
        valid=False,
        errors=tuple(errors),
        events=(),
        plan_version_id="",
        original_xlsx_sha256=sha256(raw).hexdigest().upper(),
        normalized_events_sha256="",
    )


def _rows(sheet) -> list[tuple[int, dict[str, Any]]]:
    values = list(sheet.iter_rows(values_only=True))
    headers = [str(value).strip() for value in values[0]]
    return [
        (row_number, dict(zip(headers, row, strict=True)))
        for row_number, row in enumerate(values[1:], 2)
        if any(value is not None and str(value).strip() for value in row)
    ]


def _headers(sheet) -> tuple[str, ...]:
    first = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
    return tuple(str(value).strip() for value in first if value is not None)


def _simulated_at(value: Any) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_TZ)
    return parsed.astimezone(_TZ).replace(second=0, microsecond=0)


def _yes(value: Any) -> bool:
    return str(value or "否").strip().lower() in {"是", "true", "yes", "1"}


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _is_sha256(value: Any) -> bool:
    resolved = str(value or "").strip()
    return len(resolved) == 64 and all(
        character in "0123456789abcdefABCDEF" for character in resolved
    )


def _cost_fact(row: dict[str, Any], fields: tuple[str, str, str, str]) -> MoneyAmount:
    _, status_field, amount_field, evidence_field = fields
    status = ValueStatus(str(row.get(status_field) or "").strip().upper())
    evidence = str(row.get(evidence_field) or "").strip().upper()
    if status is ValueStatus.KNOWN:
        return MoneyAmount(status, float(row[amount_field]), evidence)
    return MoneyAmount(status, None, evidence)


def freeze_arrival_plan(
    imported: ArrivalPlanImportResult,
    *,
    frozen_at: datetime,
) -> FrozenArrivalPlan:
    if not imported.valid:
        raise ValueError("arrival_plan_must_be_valid_before_freeze")
    normalized_frozen_at = _simulated_at(frozen_at).isoformat()
    body = {
        "contract_version": ARRIVAL_PLAN_CONTRACT_VERSION,
        "status": "FROZEN",
        "plan_version_id": imported.plan_version_id,
        "original_xlsx_sha256": imported.original_xlsx_sha256,
        "normalized_events_sha256": imported.normalized_events_sha256,
        "frozen_at": normalized_frozen_at,
        "execution_scope": "SIMULATION",
        "external_writeback_count": 0,
        "production_release_allowed": False,
    }
    return FrozenArrivalPlan(
        **{key: value for key, value in body.items() if key != "contract_version"},
        events=imported.events,
        manifest_sha256=canonical_sha256(body),
    )


def diff_arrival_plans(
    left: FrozenArrivalPlan,
    right: FrozenArrivalPlan,
) -> dict[str, Any]:
    left_events = {event.event_id: event.event_sha256 for event in left.events}
    right_events = {event.event_id: event.event_sha256 for event in right.events}
    shared = set(left_events) & set(right_events)
    added = tuple(sorted(set(right_events) - set(left_events)))
    removed = tuple(sorted(set(left_events) - set(right_events)))
    changed = tuple(
        sorted(event_id for event_id in shared if left_events[event_id] != right_events[event_id])
    )
    return {
        "identical": not (added or removed or changed),
        "left_plan_version_id": left.plan_version_id,
        "right_plan_version_id": right.plan_version_id,
        "added_event_ids": added,
        "removed_event_ids": removed,
        "changed_event_ids": changed,
    }


def bind_frozen_plan_to_run(
    plan: FrozenArrivalPlan,
    *,
    simulation_run_id: str,
    seed: int,
    config_sha256: str,
    algorithm_version: str,
    rules_version: str,
) -> SimulationRunBinding:
    if plan.status != "FROZEN":
        raise ValueError("arrival_plan_must_be_frozen_before_run_binding")
    body = {
        "simulation_run_id": str(simulation_run_id).strip(),
        "plan_version_id": plan.plan_version_id,
        "plan_manifest_sha256": plan.manifest_sha256,
        "seed": int(seed),
        "config_sha256": str(config_sha256).upper(),
        "algorithm_version": str(algorithm_version).strip(),
        "rules_version": str(rules_version).strip(),
        "execution_scope": "SIMULATION",
        "external_writeback_count": 0,
        "production_release_allowed": False,
    }
    if not all((body["simulation_run_id"], body["algorithm_version"], body["rules_version"])):
        raise ValueError("simulation_run_binding_identity_required")
    return SimulationRunBinding(
        **body,
        binding_sha256=canonical_sha256(body),
    )


def _generate_synthetic_plan_xlsx(*, seed: int, day_count: int) -> bytes:
    """Build one deterministic non-enterprise arrival-plan fixture."""
    if day_count not in {14, 30}:
        raise ValueError("synthetic_plan_day_count_invalid")
    rng = random.Random(int(seed))
    start = datetime(2026, 9, 1)
    cargo_templates = (
        ("标准纸箱", 1.0, 0.8, 0.6, 120.0, 12, "普通货物", "纸箱"),
        ("家电", 0.9, 0.7, 0.8, 65.0, 14, "易碎品", "纸箱"),
        ("机械配件", 1.2, 1.0, 0.8, 350.0, 5, "重货", "木箱"),
        ("板材", 2.4, 1.2, 0.25, 500.0, 8, "长货", "托盘"),
        ("袋装饲料", 0.8, 0.5, 0.4, 45.0, 40, "普通货物", "编织袋"),
        ("瓶装货", 0.6, 0.4, 0.4, 35.0, 50, "普通货物", "纸箱"),
        ("托盘货", 1.2, 1.0, 1.1, 220.0, 5, "普通货物", "托盘"),
        ("家具", 1.5, 0.8, 0.9, 90.0, 5, "易碎品", "纸箱"),
    )
    costs = {"6.8米": 1400.0, "9.6米": 2200.0, "13.75米": 3800.0, "17.5米": 5000.0}
    backhaul_probability_by_lane = dict(
        zip(
            LANE_NAMES,
            (0.68, 0.62, 0.55, 0.44, 0.48, 0.42, 0.35),
            strict=True,
        )
    )
    backhaul_revenue_by_lane = dict(
        zip(
            LANE_NAMES,
            (2486.0, 4380.0, 2100.0, 4650.0, 3900.0, 4200.0, 3600.0),
            strict=True,
        )
    )
    incremental_return_cost_by_lane = dict(
        zip(
            LANE_NAMES,
            (1350.0, 2300.0, 900.0, 2500.0, 2100.0, 2250.0, 1950.0),
            strict=True,
        )
    )
    daily_vehicle_targets = (
        42,
        48,
        55,
        61,
        50,
        70,
        38,
        45,
        52,
        58,
        64,
        47,
        30,
        44,
        51,
        57,
        63,
        49,
        35,
        46,
        54,
        60,
        68,
        43,
        50,
        56,
        62,
        40,
        33,
        59,
    )
    vehicle_type_pattern = (
        "6.8米",
        "9.6米",
        "13.75米",
        "13.75米",
        "17.5米",
        "9.6米",
        "13.75米",
        "9.6米",
        "13.75米",
        "17.5米",
    )
    workbook = Workbook()
    cargo_sheet = workbook.active
    cargo_sheet.title = "货物到场计划"
    cargo_sheet.append(CARGO_SHEET_FIELDS)
    vehicle_sheet = workbook.create_sheet("车辆到场计划")
    vehicle_sheet.append(VEHICLE_SHEET_FIELDS)
    cargo_sequence = 0
    vehicle_sequence = 0
    for day, vehicle_target in enumerate(daily_vehicle_targets[:day_count], 1):
        date = start + timedelta(days=day - 1)
        batch_count = 10 if day in {13, 23} else 8
        for vehicle_index in range(vehicle_target):
            lane_index = (day + vehicle_index) % len(LANE_NAMES)
            lane = LANE_NAMES[lane_index]
            vehicle_sequence += 1
            vehicle_type = vehicle_type_pattern[(vehicle_sequence - 1) % len(vehicle_type_pattern)]
            vehicle_minute = 5 * 60 + (vehicle_index * 23) % (18 * 60)
            has_expected_backhaul = vehicle_sequence % 5 != 0
            return_values = (
                (
                    "EXPECTED_BACKHAUL",
                    f"{lane}-临沂",
                    backhaul_probability_by_lane[lane],
                    backhaul_revenue_by_lane[lane],
                    "OUTBOUND_ONLY",
                    incremental_return_cost_by_lane[lane],
                    canonical_sha256(
                        {
                            "fixture": "ZS_REFERENCE_SCALE_V1",
                            "lane": lane,
                            "field": "backhaul_probability",
                        }
                    ),
                    canonical_sha256(
                        {
                            "fixture": "ZS_REFERENCE_SCALE_V1",
                            "lane": lane,
                            "field": "backhaul_revenue_mean",
                        }
                    ),
                    canonical_sha256(
                        {
                            "fixture": "ZS_REFERENCE_SCALE_V1",
                            "lane": lane,
                            "field": "incremental_return_cost",
                        }
                    ),
                )
                if has_expected_backhaul
                else ("NONE", "", 0.0, 0.0, "OUTBOUND_ONLY", 0.0, "", "", "")
            )
            vehicle_sheet.append(
                [
                    f"VEHICLE-{vehicle_sequence:05d}",
                    lane,
                    date.replace(hour=vehicle_minute // 60, minute=vehicle_minute % 60),
                    vehicle_type,
                    costs[vehicle_type],
                    *return_values,
                ]
            )
            for item_index in range(batch_count):
                cargo_sequence += 1
                template = cargo_templates[(vehicle_sequence + item_index) % len(cargo_templates)]
                name, length, width, height, weight, quantity, category, package = template
                if (
                    ((day_count == 30 and day == 26) or (day_count == 14 and day == 12))
                    and vehicle_index == 0
                    and item_index == 0
                ):
                    name, length, width, height, weight, quantity, category, package = (
                        "超长设备诊断件",
                        18.0,
                        0.8,
                        0.8,
                        1000.0,
                        1,
                        "超长货物",
                        "木架",
                    )
                cargo_minute = 30 + (
                    vehicle_index * 19 + item_index * 47 + rng.randrange(0, 11)
                ) % (23 * 60)
                arrived_at = date.replace(hour=cargo_minute // 60, minute=cargo_minute % 60)
                urgent = item_index == 0 and (day + vehicle_index) % 7 == 0
                latest = (
                    arrived_at.replace(hour=23, minute=30)
                    if urgent
                    else arrived_at + timedelta(days=1, hours=8)
                )
                low_revenue = day in {9, 19, 28} and item_index < 2
                unit_volume = length * width * height
                revenue = (
                    350.0
                    if low_revenue
                    else float(
                        650
                        + quantity * weight * 0.35
                        + quantity * unit_volume * 45
                        + lane_index * 30
                    )
                )
                cargo_id = f"CARGO-{cargo_sequence:06d}"
                provisional_costs = (
                    ("KNOWN", round(quantity * 1.25, 2)),
                    ("KNOWN", round(quantity * 0.6, 2) if urgent else 0.0),
                    ("NOT_APPLICABLE", None),
                    ("KNOWN", round(quantity * 2.5, 2)),
                    ("KNOWN", round(quantity * 0.75, 2)),
                )
                cost_values = tuple(
                    value
                    for (field, _, _, _), (status, amount) in zip(
                        _CARGO_COST_FIELDS, provisional_costs, strict=True
                    )
                    for value in (
                        status,
                        amount,
                        canonical_sha256(
                            {
                                "assumption_status": "PROVISIONAL_ASSUMPTION",
                                "evidence_label": "NON_ENTERPRISE_FIXTURE",
                                "fixture": "ZS_REFERENCE_SCALE_V1",
                                "cargo_id": cargo_id,
                                "cost_component": field,
                            }
                        ),
                    )
                )
                cargo_sheet.append(
                    [
                        cargo_id,
                        f"WB-{seed}-{cargo_sequence:06d}",
                        name,
                        lane,
                        arrived_at,
                        length,
                        width,
                        height,
                        weight,
                        quantity,
                        category,
                        package,
                        "是" if category == "易碎品" else "否",
                        "是" if urgent else "否",
                        latest,
                        round(revenue, 2),
                        *cost_values,
                    ]
                )
    header_fill = PatternFill("solid", fgColor="1F4E78")
    for sheet in (cargo_sheet, vehicle_sheet):
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        sheet.row_dimensions[1].height = 36
        for cell in sheet[1]:
            cell.font = Font(name="Arial", bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.font = Font(name="Arial", size=10)
        for column in sheet.columns:
            letter = column[0].column_letter
            header = str(column[0].value or "")
            if header.endswith("证据SHA256"):
                width = 66
            elif header.endswith("成本状态"):
                width = 24
            elif "时间" in header:
                width = 22
            elif header.endswith("ID") or header == "运单号":
                width = 24
            elif header.endswith("元"):
                width = 18
            else:
                width = min(24, max(12, max(len(str(cell.value or "")) for cell in column) + 2))
            sheet.column_dimensions[letter].width = width
            if "时间" in header:
                for cell in column[1:]:
                    cell.number_format = "yyyy-mm-dd hh:mm"
            elif header.endswith("元"):
                for cell in column[1:]:
                    cell.number_format = "#,##0.00"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def generate_synthetic_14_day_rolling_plan_xlsx(*, seed: int = 20260825) -> bytes:
    """Build the 14-day rolling-horizon engineering fixture."""
    return _generate_synthetic_plan_xlsx(seed=seed, day_count=14)


def generate_synthetic_30_day_plan_xlsx(*, seed: int = 20260825) -> bytes:
    """Build the frozen legacy fixture used by the 30-day simulation."""
    return _generate_synthetic_plan_xlsx(seed=seed, day_count=30)


def import_arrival_plan_xlsx(
    raw: bytes,
    *,
    filename: str,
    source: str,
) -> ArrivalPlanImportResult:
    """Normalize one approved two-sheet workbook into deterministic events."""
    try:
        workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, OSError, ValueError):
        return _invalid_result(
            raw,
            [
                {
                    "code": "invalid_workbook",
                    "sheet": None,
                    "row": None,
                    "field": None,
                    "message": "文件不是可读取的 XLSX 工作簿",
                }
            ],
        )
    required_sheets = ("货物到场计划", "车辆到场计划")
    missing = [name for name in required_sheets if name not in workbook.sheetnames]
    if missing:
        return _invalid_result(
            raw,
            [
                {
                    "code": "required_sheet_missing",
                    "sheet": name,
                    "row": None,
                    "field": None,
                    "message": f"缺少必需工作表：{name}",
                }
                for name in missing
            ],
        )
    field_errors = []
    for sheet_name, required in (
        ("货物到场计划", CARGO_SHEET_FIELDS),
        ("车辆到场计划", VEHICLE_SHEET_FIELDS),
    ):
        headers = set(_headers(workbook[sheet_name]))
        field_errors.extend(
            {
                "code": "required_field_missing",
                "sheet": sheet_name,
                "row": 1,
                "field": field,
                "message": f"缺少必填字段：{field}",
            }
            for field in required
            if field not in headers
        )
    if field_errors:
        return _invalid_result(raw, field_errors)
    cargo_rows = _rows(workbook["货物到场计划"])
    vehicle_rows = _rows(workbook["车辆到场计划"])
    errors: list[dict[str, Any]] = []
    for sheet_name, rows in (
        ("货物到场计划", cargo_rows),
        ("车辆到场计划", vehicle_rows),
    ):
        if not rows:
            errors.append(
                {
                    "code": "data_row_required",
                    "sheet": sheet_name,
                    "row": None,
                    "field": None,
                    "message": f"{sheet_name}至少需要一行数据",
                }
            )
    arrival_times: list[datetime] = []
    seen_cargo_ids: set[str] = set()
    for row_number, row in cargo_rows:
        cargo_id = str(row.get("货物ID") or "").strip()
        cargo_name = str(row.get("货物名称") or "").strip()
        lane = str(row.get("专线") or "").strip()
        for field, value in (("货物ID", cargo_id), ("货物名称", cargo_name)):
            if not value:
                errors.append(
                    {
                        "code": "required_text",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": field,
                        "message": f"{field}不能为空",
                    }
                )
        if cargo_id in seen_cargo_ids:
            errors.append(
                {
                    "code": "duplicate_id",
                    "sheet": "货物到场计划",
                    "row": row_number,
                    "field": "货物ID",
                    "message": f"货物ID重复：{cargo_id}",
                }
            )
        seen_cargo_ids.add(cargo_id)
        if lane not in LANE_NAMES:
            errors.append(
                {
                    "code": "unknown_lane",
                    "sheet": "货物到场计划",
                    "row": row_number,
                    "field": "专线",
                    "message": f"未知专线：{lane}",
                }
            )
        arrived_at = None
        latest_dispatch_at = None
        try:
            arrived_at = _simulated_at(row.get("到场时间"))
            arrival_times.append(arrived_at)
        except (TypeError, ValueError):
            errors.append(
                {
                    "code": "invalid_datetime",
                    "sheet": "货物到场计划",
                    "row": row_number,
                    "field": "到场时间",
                    "message": "到场时间必须是有效日期时间",
                }
            )
        try:
            latest_dispatch_at = _simulated_at(row.get("最晚发车时间"))
        except (TypeError, ValueError):
            errors.append(
                {
                    "code": "invalid_datetime",
                    "sheet": "货物到场计划",
                    "row": row_number,
                    "field": "最晚发车时间",
                    "message": "最晚发车时间必须是有效日期时间",
                }
            )
        if (
            arrived_at is not None
            and latest_dispatch_at is not None
            and latest_dispatch_at < arrived_at
        ):
            errors.append(
                {
                    "code": "latest_dispatch_before_arrival",
                    "sheet": "货物到场计划",
                    "row": row_number,
                    "field": "最晚发车时间",
                    "message": "最晚发车时间不得早于到场时间",
                }
            )
        for field in ("长度米", "宽度米", "高度米", "单件重量千克"):
            value = _number(row.get(field))
            if value is None or value <= 0:
                errors.append(
                    {
                        "code": "positive_number_required",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": field,
                        "message": f"{field}必须是正数",
                    }
                )
        dimensions = tuple(_number(row.get(field)) for field in ("长度米", "宽度米", "高度米"))
        if all(value is not None and value > 0 for value in dimensions):
            unit_volume_m3 = math.prod(dimensions)
            scaled_volume = unit_volume_m3 * VOLUME_SCALE
            if not math.isfinite(unit_volume_m3):
                errors.append(
                    {
                        "code": "unit_volume_not_finite",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": "长度米/宽度米/高度米",
                        "message": "三边计算出的单件体积必须是有限数值",
                    }
                )
            elif not math.isfinite(scaled_volume) or scaled_volume > MAX_SCALED_VALUE:
                errors.append(
                    {
                        "code": "unit_volume_above_solver_range",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": "长度米/宽度米/高度米",
                        "message": "三边计算出的单件体积超出求解器可表示范围",
                    }
                )
            elif int(round(scaled_volume)) <= 0:
                errors.append(
                    {
                        "code": "unit_volume_below_resolution",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": "长度米/宽度米/高度米",
                        "message": "三边计算出的单件体积低于系统可表示精度",
                    }
                )
        unit_weight_kg = _number(row.get("单件重量千克"))
        if unit_weight_kg is not None and unit_weight_kg > 0:
            scaled_weight = unit_weight_kg * WEIGHT_SCALE
            if not math.isfinite(scaled_weight) or scaled_weight > MAX_SCALED_VALUE:
                errors.append(
                    {
                        "code": "unit_weight_above_solver_range",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": "单件重量千克",
                        "message": "单件重量超出求解器可表示范围",
                    }
                )
            elif int(round(scaled_weight)) <= 0:
                errors.append(
                    {
                        "code": "unit_weight_below_resolution",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": "单件重量千克",
                        "message": "单件重量低于系统可表示精度",
                    }
                )
        quantity = _number(row.get("数量"))
        if quantity is None or quantity <= 0 or not quantity.is_integer():
            errors.append(
                {
                    "code": "positive_integer_required",
                    "sheet": "货物到场计划",
                    "row": row_number,
                    "field": "数量",
                    "message": "数量必须是正整数",
                }
            )
        revenue = _number(row.get("预计收入元"))
        if revenue is None or revenue < 0:
            errors.append(
                {
                    "code": "nonnegative_number_required",
                    "sheet": "货物到场计划",
                    "row": row_number,
                    "field": "预计收入元",
                    "message": "预计收入元必须是非负数",
                }
            )
        for _, status_field, amount_field, evidence_field in _CARGO_COST_FIELDS:
            status = str(row.get(status_field) or "").strip().upper()
            amount = _number(row.get(amount_field))
            if status not in _COST_STATUS_VALUES:
                errors.append(
                    {
                        "code": "unknown_cost_status",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": status_field,
                        "message": f"{status_field}必须是 KNOWN、MISSING 或 NOT_APPLICABLE",
                    }
                )
            elif status == ValueStatus.KNOWN.value and (amount is None or amount < 0):
                errors.append(
                    {
                        "code": "cost_amount_required",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": amount_field,
                        "message": f"{amount_field}在 KNOWN 状态下必须是非负数",
                    }
                )
            elif status != ValueStatus.KNOWN.value and row.get(amount_field) not in (None, ""):
                errors.append(
                    {
                        "code": "cost_amount_must_be_blank",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": amount_field,
                        "message": f"{amount_field}在 {status} 状态下必须留空",
                    }
                )
            if not _is_sha256(row.get(evidence_field)):
                errors.append(
                    {
                        "code": "cost_evidence_required",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": evidence_field,
                        "message": f"{evidence_field}必须是有效 SHA-256",
                    }
                )
        for field in ("易碎", "紧急"):
            if str(row.get(field) or "").strip().lower() not in _BOOLEAN_VALUES:
                errors.append(
                    {
                        "code": "boolean_value_invalid",
                        "sheet": "货物到场计划",
                        "row": row_number,
                        "field": field,
                        "message": f"{field}只能填写是或否",
                    }
                )
    seen_vehicle_ids: set[str] = set()
    for row_number, row in vehicle_rows:
        vehicle_id = str(row.get("车辆ID") or "").strip()
        lane = str(row.get("专线") or "").strip()
        vehicle_type = str(row.get("车型") or "").strip()
        if not vehicle_id:
            errors.append(
                {
                    "code": "required_text",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "车辆ID",
                    "message": "车辆ID不能为空",
                }
            )
        if vehicle_id in seen_vehicle_ids:
            errors.append(
                {
                    "code": "duplicate_id",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "车辆ID",
                    "message": f"车辆ID重复：{vehicle_id}",
                }
            )
        seen_vehicle_ids.add(vehicle_id)
        if lane not in LANE_NAMES:
            errors.append(
                {
                    "code": "unknown_lane",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "专线",
                    "message": f"未知专线：{lane}",
                }
            )
        try:
            arrival_times.append(_simulated_at(row.get("到场时间")))
        except (TypeError, ValueError):
            errors.append(
                {
                    "code": "invalid_datetime",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "到场时间",
                    "message": "到场时间必须是有效日期时间",
                }
            )
        if vehicle_type not in VEHICLE_TYPE_IDS:
            errors.append(
                {
                    "code": "unknown_vehicle_type",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "车型",
                    "message": f"未知车型：{vehicle_type}",
                }
            )
        cost = _number(row.get("预计成本元"))
        if cost is None or cost <= 0:
            errors.append(
                {
                    "code": "positive_number_required",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "预计成本元",
                    "message": "预计成本元必须是正数",
                }
            )
        cost_scope = str(row.get("成本口径") or "").strip()
        incremental_return_cost = _number(row.get("返程增量成本元"))
        return_mode = str(row.get("返程模式") or "").strip()
        if return_mode not in RETURN_MODES:
            errors.append(
                {
                    "code": "unknown_return_mode",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "返程模式",
                    "message": f"未知返程模式：{return_mode}",
                }
            )
        if cost_scope not in COST_SCOPES:
            errors.append(
                {
                    "code": "unknown_cost_scope",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "成本口径",
                    "message": f"未知成本口径：{cost_scope}",
                }
            )
        if return_mode == "CONFIRMED_RETURN_LOAD":
            errors.append(
                {
                    "code": "confirmed_return_load_not_supported",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "返程模式",
                    "message": "已确认返程装货需要远端装货节点，当前合同不允许模拟为本仓装货",
                }
            )
        if return_mode == "EXPECTED_BACKHAUL":
            probability = _number(row.get("返程货源概率"))
            revenue_mean = _number(row.get("返程预计收入元"))
            if probability is None or not 0 < probability <= 1:
                errors.append(
                    {
                        "code": "backhaul_probability_out_of_range",
                        "sheet": "车辆到场计划",
                        "row": row_number,
                        "field": "返程货源概率",
                        "message": "返程货源概率必须在 (0, 1] 范围内",
                    }
                )
            if revenue_mean is None or revenue_mean <= 0:
                errors.append(
                    {
                        "code": "positive_number_required",
                        "sheet": "车辆到场计划",
                        "row": row_number,
                        "field": "返程预计收入元",
                        "message": "返程预计收入元必须是正数",
                    }
                )
            if not str(row.get("返程线路ID") or "").strip():
                errors.append(
                    {
                        "code": "backhaul_lane_required",
                        "sheet": "车辆到场计划",
                        "row": row_number,
                        "field": "返程线路ID",
                        "message": "期望返程必须提供返程线路ID",
                    }
                )
            if cost_scope != "ROUND_TRIP" and (
                incremental_return_cost is None or incremental_return_cost <= 0
            ):
                errors.append(
                    {
                        "code": "positive_number_required",
                        "sheet": "车辆到场计划",
                        "row": row_number,
                        "field": "返程增量成本元",
                        "message": "去程成本口径必须提供正的返程增量成本",
                    }
                )
            for field in (
                "返程概率证据SHA256",
                "返程定价证据SHA256",
                "返程成本证据SHA256",
            ):
                if not _is_sha256(row.get(field)):
                    errors.append(
                        {
                            "code": "backhaul_evidence_required",
                            "sheet": "车辆到场计划",
                            "row": row_number,
                            "field": field,
                            "message": f"期望返程必须提供有效的{field}",
                        }
                    )
        if (
            cost_scope == "ROUND_TRIP"
            and incremental_return_cost is not None
            and incremental_return_cost > 0
        ):
            errors.append(
                {
                    "code": "backhaul_cost_scope_conflict",
                    "sheet": "车辆到场计划",
                    "row": row_number,
                    "field": "返程增量成本元",
                    "message": "往返成本口径不得重复填写返程增量成本",
                }
            )
    if arrival_times and (max(arrival_times).date() - min(arrival_times).date()).days > 29:
        errors.append(
            {
                "code": "plan_horizon_exceeded",
                "sheet": None,
                "row": None,
                "field": None,
                "message": "到场计划不得超过连续 30 个自然日",
            }
        )
    if errors:
        return _invalid_result(raw, errors)
    normalized = {
        "contract_version": ARRIVAL_PLAN_CONTRACT_VERSION,
        "source": str(source),
        "cargo": [row for _, row in cargo_rows],
        "vehicles": [row for _, row in vehicle_rows],
    }
    scenario_id = "PLAN-" + canonical_sha256(normalized)[:16].upper()
    pending: list[tuple[datetime, str, dict[str, Any]]] = []
    for _, row in cargo_rows:
        arrived_at = _simulated_at(row["到场时间"])
        latest_dispatch_at = _simulated_at(row["最晚发车时间"])
        cargo_id = str(row["货物ID"]).strip()
        assumption_status = str(row.get("经济假设状态") or "").strip()
        if assumption_status not in {
            "PROVISIONAL_ASSUMPTION",
            "USER_PROVIDED_UNVERIFIED",
        }:
            assumption_status = (
                "PROVISIONAL_ASSUMPTION"
                if source == "SYNTHETIC_XLSX"
                else "USER_PROVIDED_UNVERIFIED"
            )
        payload = {
            "order_id": cargo_id,
            "cargo_id": cargo_id,
            "waybill_no": str(row.get("运单号") or "").strip(),
            "cargo_name": str(row["货物名称"]).strip(),
            "destination": str(row["专线"]).strip(),
            "unit_length_m": float(row["长度米"]),
            "unit_width_m": float(row["宽度米"]),
            "unit_height_m": float(row["高度米"]),
            "unit_volume_m3": round(
                float(row["长度米"]) * float(row["宽度米"]) * float(row["高度米"]),
                6,
            ),
            "unit_weight_kg": float(row["单件重量千克"]),
            "quantity": int(row["数量"]),
            "category": str(row.get("类别") or "普通货物").strip(),
            "package": str(row.get("包装") or "未提供").strip(),
            "fragile": _yes(row.get("易碎")),
            "urgent": _yes(row.get("紧急")),
            "latest_dispatch_at": latest_dispatch_at.isoformat(),
            "expected_revenue_yuan": float(row["预计收入元"]),
            **{
                field: _cost_fact(row, cost_fields)
                for cost_fields in _CARGO_COST_FIELDS
                for field in (cost_fields[0],)
            },
            "economic_assumption_status": assumption_status,
            "economic_evidence_label": (
                "NON_ENTERPRISE_FIXTURE" if source == "SYNTHETIC_XLSX" else assumption_status
            ),
            "economic_assumption_note": str(row.get("经济假设说明") or "").strip(),
            "lane": str(row["专线"]).strip(),
        }
        pending.append((arrived_at, "ORDER", payload))
    for _, row in vehicle_rows:
        arrived_at = _simulated_at(row["到场时间"])
        pending.append(
            (
                arrived_at,
                "VEHICLE",
                {
                    "vehicle_id": str(row["车辆ID"]).strip(),
                    "vehicle_type": str(row["车型"]).strip(),
                    "lane": str(row["专线"]).strip(),
                    "expected_cost_yuan": float(row["预计成本元"]),
                    "backhaul": {
                        "return_mode": str(row.get("返程模式") or "NONE").strip(),
                        "return_lane_id": str(row.get("返程线路ID") or "").strip(),
                        "probability": float(row.get("返程货源概率") or 0.0),
                        "revenue_mean_yuan": float(row.get("返程预计收入元") or 0.0),
                        "cost_scope": str(row.get("成本口径") or "OUTBOUND_ONLY").strip(),
                        "incremental_return_cost_yuan": float(row.get("返程增量成本元") or 0.0),
                        "probability_evidence_sha256": str(row.get("返程概率证据SHA256") or "")
                        .strip()
                        .upper(),
                        "pricing_evidence_sha256": str(row.get("返程定价证据SHA256") or "")
                        .strip()
                        .upper(),
                        "cost_evidence_sha256": str(row.get("返程成本证据SHA256") or "")
                        .strip()
                        .upper(),
                        "evidence_label": (
                            "NON_ENTERPRISE_FIXTURE"
                            if source == "SYNTHETIC_XLSX"
                            else "USER_PROVIDED_UNVERIFIED"
                        ),
                    },
                },
            )
        )
    pending.sort(key=lambda item: (item[0], item[1], canonical_sha256(item[2])))
    plan_start = min(item[0].date() for item in pending)
    plan_end = max(item[0].date() for item in pending)
    plan_day_count = (plan_end - plan_start).days + 1
    development_day_count = min(
        plan_day_count,
        max(1, math.ceil(plan_day_count * 2 / 3)),
    )
    events: list[WarehouseEvent] = []
    for sequence, (arrived_at, entity_type, payload) in enumerate(pending, 1):
        day_number = (arrived_at.date() - plan_start).days + 1
        payload = {
            **payload,
            "simulation_day": day_number,
            "dataset_split": (
                "DEVELOPMENT" if day_number <= development_day_count else "FROZEN_VALIDATION"
            ),
        }
        if plan_day_count == 14:
            window_start = arrived_at.replace(hour=0, minute=0, second=0, microsecond=0)
            payload.update(
                {
                    "rolling_horizon_days": 14,
                    "rolling_window_start": window_start.isoformat(),
                    "rolling_window_end": (window_start + timedelta(days=13)).isoformat(),
                }
            )
        entity_id = payload["order_id"] if entity_type == "ORDER" else payload["vehicle_id"]
        common = {
            "scenario_id": scenario_id,
            "simulated_at": arrived_at,
            "recorded_at": arrived_at,
            "source_sequence": sequence,
            "source": str(source),
            "actor_role": "SYSTEM_SIMULATOR",
            "planned_or_actual": "PLANNED",
            "causation_id": None,
            "correlation_id": scenario_id,
        }
        if entity_type == "ORDER":
            arrived_id = f"{scenario_id}-ORDER-{entity_id}"
            events.append(
                WarehouseEvent(
                    event_id=arrived_id,
                    event_type="ORDER_ARRIVED",
                    entity_type="ORDER",
                    entity_id=entity_id,
                    idempotency_key=arrived_id,
                    payload=payload,
                    **common,
                )
            )
            events.append(
                WarehouseEvent(
                    event_id=f"{scenario_id}-CARGO-{entity_id}",
                    event_type="CARGO_READY",
                    entity_type="CARGO",
                    entity_id=entity_id,
                    idempotency_key=f"{scenario_id}-CARGO-{entity_id}",
                    causation_id=arrived_id,
                    payload={
                        "order_id": entity_id,
                        "quantity": payload["quantity"],
                        "simulation_day": payload["simulation_day"],
                        "dataset_split": payload["dataset_split"],
                        **(
                            {
                                "rolling_horizon_days": payload["rolling_horizon_days"],
                                "rolling_window_start": payload["rolling_window_start"],
                                "rolling_window_end": payload["rolling_window_end"],
                            }
                            if "rolling_horizon_days" in payload
                            else {}
                        ),
                    },
                    **{key: value for key, value in common.items() if key != "causation_id"},
                )
            )
        else:
            event_id = f"{scenario_id}-VEHICLE-{entity_id}"
            events.append(
                WarehouseEvent(
                    event_id=event_id,
                    event_type="VEHICLE_AVAILABLE",
                    entity_type="VEHICLE",
                    entity_id=entity_id,
                    idempotency_key=event_id,
                    payload=payload,
                    **common,
                )
            )
    scheduled_events = tuple(sorted(events, key=lambda event: event.sort_key))
    return ArrivalPlanImportResult(
        valid=True,
        errors=(),
        events=scheduled_events,
        plan_version_id=scenario_id,
        original_xlsx_sha256=sha256(raw).hexdigest().upper(),
        normalized_events_sha256=warehouse_event_stream_sha256(scheduled_events),
    )


__all__ = [
    "ARRIVAL_PLAN_CONTRACT_VERSION",
    "ArrivalPlanImportResult",
    "FrozenArrivalPlan",
    "CARGO_SHEET_FIELDS",
    "LANE_NAMES",
    "VEHICLE_SHEET_FIELDS",
    "VEHICLE_TYPE_IDS",
    "SimulationRunBinding",
    "bind_frozen_plan_to_run",
    "diff_arrival_plans",
    "freeze_arrival_plan",
    "generate_synthetic_14_day_rolling_plan_xlsx",
    "generate_synthetic_30_day_plan_xlsx",
    "import_arrival_plan_xlsx",
]
