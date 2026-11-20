"""Read-only display model and XLSX writer for loading guidance exports."""

from __future__ import annotations

from collections import Counter
import json
from math import ceil
from pathlib import Path
import re
from typing import Any, Mapping

from src.loadagent.exports.loading_visualization import build_loading_viewer_payload
from src.loadagent.exports._xlsx_util import safe_xlsx_text as _safe_xlsx_text


MAX_BOXES_PER_GUIDE_STEP = 40
MAX_INSTRUCTION_CLASSES_PER_STEP = 4
MAX_GUIDE_STEPS = 12
HEIGHT_LEVEL_TOLERANCE_CM = 0.5

XLSX_HEADERS = (
    "指导步骤",
    "装车顺序",
    "车辆",
    "车型",
    "规格组",
    "货物编号",
    "货物名称",
    "卸货顺序",
    "X坐标(cm)",
    "Y坐标(cm)",
    "Z坐标(cm)",
    "占用长(cm)",
    "占用宽(cm)",
    "占用高(cm)",
    "放置姿态",
    "单件重量(kg)",
    "风险代码",
)


def _numeric(value: object) -> int | float | None:
    if value is None or value == "":
        return None
    number = float(value)
    return int(number) if number.is_integer() else number


def _json_key(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _spec_group(box: Mapping[str, Any]) -> str:
    cargo_id = str(box.get("cargo_id") or "").strip()
    match = re.match(r"^(.+?)[-_]\d+$", cargo_id)
    if match and match.group(1):
        return match.group(1)
    category = str(box.get("category") or "").strip()
    if category:
        return category
    return cargo_id or "未分类"


def _cargo_display_name(box: Mapping[str, Any], spec_group: str) -> str:
    name = str(box.get("cargo_name") or "").strip()
    return name or f"规格组 {spec_group}"


def _instruction_key(box: Mapping[str, Any]) -> tuple[str, str, str, tuple[str, ...]]:
    return (
        str(box["spec_group"]),
        str(box.get("orientation_label") or "未提供"),
        _json_key(box.get("unload_seq")),
        tuple(str(value) for value in box.get("risk_codes") or []),
    )


def _guide_step_budget(box_count: int) -> int:
    """Return a bounded per-vehicle page budget independent of SKU count."""
    if box_count <= 4:
        return 1
    if box_count <= 20:
        return min(3, box_count)
    if box_count <= 50:
        return 4
    if box_count <= 200:
        return 8
    if box_count <= 500:
        return 10
    return MAX_GUIDE_STEPS


def _box_z(box: Mapping[str, Any]) -> float:
    try:
        return float(box.get("z") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _add_milestone(
    candidates: dict[int, dict[str, Any]],
    index: int,
    *,
    score: int,
    milestone_type: str,
    label: str,
    reason: str,
    box_count: int,
) -> None:
    index = max(1, min(index, box_count))
    previous = candidates.get(index)
    candidate = {
        "score": score,
        "milestone_type": milestone_type,
        "milestone_label": label,
        "milestone_reason": reason,
    }
    if previous is None or score > int(previous["score"]):
        candidates[index] = candidate
    elif score == int(previous["score"]):
        reasons = [
            part.strip()
            for part in str(previous.get("milestone_reason") or "").split("；")
            if part.strip()
        ]
        if reason not in reasons:
            reasons.append(reason)
        previous["milestone_reason"] = "；".join(reasons)


def _milestone_candidates(boxes: list[dict]) -> dict[int, dict[str, Any]]:
    """Find display-only breakpoints without changing the authoritative order."""
    count = len(boxes)
    if count == 0:
        return {}
    candidates: dict[int, dict[str, Any]] = {}
    _add_milestone(
        candidates,
        1,
        score=1000,
        milestone_type="start",
        label="开始装车",
        reason="保留首个真实装车节点作为现场起点",
        box_count=count,
    )
    _add_milestone(
        candidates,
        count,
        score=1000,
        milestone_type="final",
        label="本车装载完成",
        reason="保留本车最后一个真实装车节点",
        box_count=count,
    )

    for index in range(1, count):
        previous = boxes[index - 1]
        current = boxes[index]
        previous_unload = _json_key(previous.get("unload_seq"))
        current_unload = _json_key(current.get("unload_seq"))
        if previous_unload != current_unload:
            unload_label = current.get("unload_seq")
            _add_milestone(
                candidates,
                index,
                score=900,
                milestone_type="unload_group",
                label=f"卸货组 {unload_label} 开始",
                reason=f"装车顺序从卸货组 {previous.get('unload_seq')} 切换到 {unload_label}",
                box_count=count,
            )
        previous_operation = (
            str(previous.get("orientation_label") or "未提供"),
            tuple(str(value) for value in previous.get("risk_codes") or []),
        )
        current_operation = (
            str(current.get("orientation_label") or "未提供"),
            tuple(str(value) for value in current.get("risk_codes") or []),
        )
        if previous_operation != current_operation:
            _add_milestone(
                candidates,
                index,
                score=700,
                milestone_type="operation_change",
                label="操作要求变化",
                reason="后续货物的姿态或风险提示发生变化",
                box_count=count,
            )

    levels: list[float] = []
    for box in sorted(boxes, key=lambda item: (_box_z(item), str(item.get("cargo_id") or ""))):
        z = _box_z(box)
        if not levels or abs(z - levels[-1]) > HEIGHT_LEVEL_TOLERANCE_CM:
            levels.append(z)
    for level_index, level in enumerate(levels, 1):
        low_indices = [
            index
            for index, box in enumerate(boxes)
            if _box_z(box) <= level + HEIGHT_LEVEL_TOLERANCE_CM
        ]
        if len(low_indices) < 2:
            continue
        last_low = max(low_indices)
        if last_low >= count - 1:
            continue
        if not all(
            _box_z(box) > level + HEIGHT_LEVEL_TOLERANCE_CM for box in boxes[last_low + 1 :]
        ):
            continue
        _add_milestone(
            candidates,
            last_low + 1,
            score=800,
            milestone_type="height_boundary",
            label=f"高度层级 {level_index} 完成",
            reason="后续货物不再回填到当前高度，形成明确的高度分界",
            box_count=count,
        )
    return candidates


def _select_milestone_breakpoints(boxes: list[dict]) -> list[tuple[int, dict[str, Any]]]:
    count = len(boxes)
    if count == 0:
        return []
    budget = _guide_step_budget(count)
    candidates = _milestone_candidates(boxes)
    if count <= 4 and any(
        int(value["score"]) >= 700 and index not in {1, count}
        for index, value in candidates.items()
    ):
        budget = min(3, count)
    if budget == 1:
        return [(count, candidates[count])]
    progress_indexes = {
        max(1, min(count, int(round(count * fraction)))) for fraction in (0.25, 0.5, 0.75)
    }
    for index in progress_indexes:
        _add_milestone(
            candidates,
            index,
            score=100,
            milestone_type="progress",
            label=f"阶段进度 {round(index / count * 100)}%",
            reason="自然装车节点不足时使用的进度补充节点",
            box_count=count,
        )

    selected = [1] if count > 1 else [1]
    if count > 1:
        selected.append(count)
    min_gap = max(1, ceil(count / max(budget * 2, 1)))
    ranked = sorted(
        ((index, value) for index, value in candidates.items() if index not in {1, count}),
        key=lambda item: (-int(item[1]["score"]), item[0]),
    )
    for index, _ in ranked:
        if len(selected) >= budget:
            break
        if any(abs(index - chosen) < min_gap for chosen in selected):
            continue
        selected.append(index)
    if len(selected) < min(budget, count):
        for index in sorted(candidates):
            if index in selected:
                continue
            selected.append(index)
            if len(selected) >= min(budget, count):
                break
    selected = sorted(set(selected))
    return [(index, candidates[index]) for index in selected]


def _guide_steps(boxes: list[dict], start_step: int) -> tuple[list[dict], int]:
    steps: list[dict] = []
    next_step = start_step
    breakpoints = _select_milestone_breakpoints(boxes)
    previous_end = 0
    for vehicle_step, (end_index, milestone) in enumerate(breakpoints, 1):
        current = boxes[previous_end:end_index]
        if not current:
            continue
        next_step += 1
        instruction_counts = Counter(_instruction_key(box) for box in current)
        instructions = []
        for key, count in instruction_counts.items():
            spec_group, orientation, unload_group, risks = key
            representative = next(box for box in current if _instruction_key(box) == key)
            instructions.append(
                {
                    "spec_group": spec_group,
                    "cargo_name": representative["cargo_display_name"],
                    "count": count,
                    "orientation": orientation,
                    "dimensions_cm": (
                        representative["dim_x"],
                        representative["dim_y"],
                        representative["dim_z"],
                    ),
                    "unload_group": representative.get("unload_seq"),
                    "risk_codes": list(risks),
                    "color": representative.get("color"),
                }
            )
        for box in current:
            box["guide_step"] = next_step
            box["vehicle_step"] = vehicle_step
        steps.append(
            {
                "guide_step": next_step,
                "vehicle_step": vehicle_step,
                "start_load_seq": current[0]["load_seq"],
                "end_load_seq": current[-1]["load_seq"],
                "box_count": len(current),
                "cumulative_count": end_index,
                "cargo_ids": [box["cargo_id"] for box in current],
                "boxes": current,
                "instructions": instructions,
                "instruction_class_count": len(instructions),
                "milestone_type": milestone["milestone_type"],
                "milestone_label": milestone["milestone_label"],
                "milestone_reason": milestone["milestone_reason"],
            }
        )
        previous_end = end_index
    return steps, next_step


def build_loading_guide_model(decision: dict) -> dict:
    """Derive guide steps from authoritative visualization facts without mutation."""
    visualization = decision.get("visualization") or {}
    unplaced_items = [
        dict(row) for row in decision.get("unplaced_df") or [] if isinstance(row, Mapping)
    ]
    unplaced_count = len(unplaced_items or visualization.get("unplaced_cargo_ids") or [])
    if not visualization.get("valid"):
        return {
            "trace_id": str(decision.get("trace_id") or visualization.get("trace_id") or ""),
            "valid": False,
            "reason": "no_executable_placement",
            "placed_count": len(decision.get("result_df") or []),
            "unplaced_count": unplaced_count,
            "unplaced_items": unplaced_items,
            "vehicles": [],
            "specifications": [],
        }

    payload = build_loading_viewer_payload(visualization)
    raw_vehicles = {
        str(vehicle.get("vehicle_id")): vehicle for vehicle in visualization.get("vehicles") or []
    }
    vehicles: list[dict] = []
    all_boxes: list[dict] = []
    next_guide_step = 0
    for payload_vehicle in sorted(
        payload["vehicles"],
        key=lambda vehicle: str(vehicle.get("vehicle_id") or ""),
    ):
        vehicle_id = str(payload_vehicle["vehicle_id"])
        raw_boxes = {
            str(box.get("cargo_id")): box
            for box in (raw_vehicles.get(vehicle_id) or {}).get("boxes") or []
        }
        boxes: list[dict] = []
        for payload_box in sorted(
            payload_vehicle["boxes"],
            key=lambda box: (_numeric(box.get("load_seq")) or 0, str(box.get("cargo_id") or "")),
        ):
            cargo_id = str(payload_box["cargo_id"])
            raw_box = raw_boxes.get(cargo_id) or {}
            spec_group = _spec_group(payload_box)
            box = {
                **payload_box,
                "orientation": raw_box.get("orientation"),
                "spec_group": spec_group,
                "cargo_display_name": _cargo_display_name(payload_box, spec_group),
            }
            boxes.append(box)
        steps, next_guide_step = _guide_steps(boxes, next_guide_step)
        unload_groups: list[object] = []
        risk_codes: set[str] = set()
        for box in boxes:
            unload_group = box.get("unload_seq")
            if _json_key(unload_group) not in {_json_key(value) for value in unload_groups}:
                unload_groups.append(unload_group)
            risk_codes.update(str(value) for value in box.get("risk_codes") or [])
        vehicles.append(
            {
                "vehicle_id": vehicle_id,
                "vehicle_type": payload_vehicle.get("vehicle_type") or "未提供",
                "inner_length_cm": payload_vehicle["inner_length_cm"],
                "inner_width_cm": payload_vehicle["inner_width_cm"],
                "inner_height_cm": payload_vehicle["inner_height_cm"],
                "totals": payload_vehicle["totals"],
                "boxes": boxes,
                "steps": steps,
                "step_count": len(steps),
                "unload_groups": unload_groups,
                "risk_codes": sorted(risk_codes),
            }
        )
        all_boxes.extend(boxes)

    specifications: list[dict] = []
    groups: dict[tuple, list[dict]] = {}
    for box in all_boxes:
        key = (
            box["spec_group"],
            box["cargo_display_name"],
            box["dim_x"],
            box["dim_y"],
            box["dim_z"],
            box.get("weight_kg"),
            box.get("color"),
            tuple(box.get("risk_codes") or []),
        )
        groups.setdefault(key, []).append(box)
    for key, grouped in groups.items():
        spec_group, name, dx, dy, dz, weight, color, risks = key
        specifications.append(
            {
                "spec_group": spec_group,
                "cargo_name": name,
                "count": len(grouped),
                "dimensions_cm": (dx, dy, dz),
                "weight_kg": weight,
                "total_volume_m3": sum(float(box["volume_m3"]) for box in grouped),
                "risk_codes": list(risks),
                "color": color,
            }
        )
    specifications.sort(key=lambda row: (str(row["spec_group"]), str(row["cargo_name"])))

    cargo_ids = [box["cargo_id"] for box in all_boxes]
    if len(cargo_ids) != len(set(cargo_ids)):
        raise ValueError("loading_guide_duplicate_cargo_id")
    placements = decision.get("result_df")
    if placements is not None and len(all_boxes) != len(placements):
        raise ValueError("loading_guide_placed_count_mismatch")
    return {
        "trace_id": str(payload.get("trace_id") or decision.get("trace_id") or ""),
        "valid": True,
        "reason": None,
        "placed_count": len(all_boxes),
        "unplaced_count": unplaced_count,
        "unplaced_items": unplaced_items,
        "totals": payload["totals"],
        "vehicles": vehicles,
        "specifications": specifications,
    }


def write_loading_detail_xlsx(
    model: dict,
    target: str | Path,
    *,
    report_identity: Mapping[str, Any] | None = None,
) -> None:
    """Write placed and unplaced cargo facts to one offline workbook."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    target = Path(target)
    identity = dict(report_identity or {})
    rows = [
        (vehicle, box)
        for vehicle in model.get("vehicles") or []
        for box in vehicle.get("boxes") or []
    ]
    if len(rows) != int(model.get("placed_count") or 0):
        raise ValueError("loading_detail_row_count_mismatch")
    unplaced_items = [
        dict(row) for row in model.get("unplaced_items") or [] if isinstance(row, Mapping)
    ]
    if len(unplaced_items) != int(model.get("unplaced_count") or 0):
        raise ValueError("loading_detail_unplaced_row_count_mismatch")
    placed_ids = [str(box.get("cargo_id") or "").strip() for _, box in rows]
    unplaced_ids = [str(row.get("cargo_id") or "").strip() for row in unplaced_items]
    if (
        any(not cargo_id for cargo_id in placed_ids + unplaced_ids)
        or len(set(placed_ids)) != len(placed_ids)
        or len(set(unplaced_ids)) != len(unplaced_ids)
        or set(placed_ids) & set(unplaced_ids)
    ):
        raise ValueError("loading_detail_cargo_partition_invalid")

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "逐件装车明细"
    sheet.sheet_view.showGridLines = False
    last_column = get_column_letter(len(XLSX_HEADERS))
    sheet.merge_cells(f"A1:{last_column}1")
    sheet["A1"] = "LoadAgent 逐件装车明细"
    sheet["A1"].font = Font(name="Microsoft YaHei", size=16, bold=True, color="FFFFFF")
    sheet["A1"].fill = PatternFill("solid", fgColor="0F766E")
    sheet["A1"].alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[1].height = 30
    sheet.merge_cells(f"A2:{last_column}2")
    version = identity.get("version_no")
    sheet["A2"] = (
        f"任务：{identity.get('task_id') or '未绑定任务'}  |  "
        f"版本：{'V' + str(version) if version is not None else '未绑定版本'}  |  "
        f"安全状态：{identity.get('safety_status') or '未提供'}  |  "
        f"已装：{model.get('placed_count', 0)} 件  |  未装：{model.get('unplaced_count', 0)} 件"
    )
    sheet["A2"].font = Font(name="Microsoft YaHei", size=10, color="334155")
    sheet["A2"].fill = PatternFill("solid", fgColor="ECFDF5")
    sheet["A2"].alignment = Alignment(vertical="center", wrap_text=True)
    sheet.merge_cells(f"A3:{last_column}3")
    sheet["A3"] = (
        "坐标原点为车尾装卸口左下角地板；X 向车头，Y 为车宽方向，Z 向上。指导步骤仅为展示分组，不改变真实装车顺序。"
    )
    sheet["A3"].font = Font(name="Microsoft YaHei", size=9, italic=True, color="64748B")
    sheet["A3"].alignment = Alignment(vertical="center", wrap_text=True)

    for column, header in enumerate(XLSX_HEADERS, 1):
        cell = sheet.cell(4, column, header)
        cell.font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0F766E")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[4].height = 34

    for row_index, (vehicle, box) in enumerate(rows, 5):
        values = (
            _numeric(box.get("guide_step")),
            _numeric(box.get("load_seq")),
            _safe_xlsx_text(vehicle.get("vehicle_id")),
            _safe_xlsx_text(vehicle.get("vehicle_type")),
            _safe_xlsx_text(box.get("spec_group")),
            _safe_xlsx_text(box.get("cargo_id")),
            _safe_xlsx_text(box.get("cargo_display_name")),
            _numeric(box.get("unload_seq")),
            _numeric(box.get("x")),
            _numeric(box.get("y")),
            _numeric(box.get("z")),
            _numeric(box.get("dim_x")),
            _numeric(box.get("dim_y")),
            _numeric(box.get("dim_z")),
            _safe_xlsx_text(box.get("orientation_label") or "未提供"),
            _numeric(box.get("weight_kg")),
            _safe_xlsx_text("、".join(str(value) for value in box.get("risk_codes") or [])),
        )
        for column, value in enumerate(values, 1):
            cell = sheet.cell(row_index, column, value)
            cell.font = Font(name="Microsoft YaHei", size=9, color="1F2937")
            cell.alignment = Alignment(vertical="center", wrap_text=column in {4, 7, 15, 17})
            if row_index % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F0FDFA")
        sheet.row_dimensions[row_index].height = 28
        for column in range(1, len(XLSX_HEADERS) + 1):
            if column in {1, 2, 8}:
                sheet.cell(row_index, column).number_format = "0"
            elif column in {9, 10, 11, 12, 13, 14, 16}:
                sheet.cell(row_index, column).number_format = "0.###"

    final_row = max(sheet.max_row, 4)
    sheet.auto_filter.ref = f"A4:{last_column}{final_row}"
    sheet.freeze_panes = "A5"
    widths = (10, 10, 18, 28, 14, 18, 20, 10, 12, 12, 12, 12, 12, 12, 20, 14, 18)
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = "1:4"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True

    unplaced_sheet = workbook.create_sheet("未装货物")
    unplaced_sheet.sheet_view.showGridLines = False
    unplaced_headers = (
        "货物编号",
        "未装主因代码",
        "原始原因代码",
        "次要原因代码",
        "阻断规则",
        "尝试车辆",
        "原因来源",
        "原因置信度",
        "建议动作代码",
        "处理建议",
    )
    unplaced_last_column = get_column_letter(len(unplaced_headers))
    unplaced_sheet.merge_cells(f"A1:{unplaced_last_column}1")
    unplaced_sheet["A1"] = "LoadAgent 未装货物与机器原因"
    unplaced_sheet["A1"].font = Font(name="Microsoft YaHei", size=16, bold=True, color="FFFFFF")
    unplaced_sheet["A1"].fill = PatternFill("solid", fgColor="9A3412")
    unplaced_sheet["A1"].alignment = Alignment(horizontal="center")
    unplaced_sheet.merge_cells(f"A2:{unplaced_last_column}2")
    unplaced_sheet["A2"] = (
        f"任务：{identity.get('task_id') or '未绑定任务'}  |  "
        f"版本：{'V' + str(version) if version is not None else '未绑定版本'}  |  "
        f"未装：{len(unplaced_items)} 件  |  "
        f"现场放行：{'已授权' if identity.get('release_allowed') else '未授权'}"
    )
    unplaced_sheet["A2"].fill = PatternFill("solid", fgColor="FFF7ED")
    unplaced_sheet["A2"].alignment = Alignment(vertical="center", wrap_text=True)
    unplaced_sheet.merge_cells(f"A3:{unplaced_last_column}3")
    unplaced_sheet["A3"] = (
        "未装原因描述当前求解记录，不等于形式化不可行证明；"
        "不得删除未装货物或把搜索未解读成物理装不下。"
    )
    unplaced_sheet["A3"].font = Font(name="Microsoft YaHei", size=9, italic=True, color="7C2D12")
    unplaced_sheet["A3"].alignment = Alignment(vertical="center", wrap_text=True)
    for column, header in enumerate(unplaced_headers, 1):
        cell = unplaced_sheet.cell(4, column, header)
        cell.font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="C2410C")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row_index, row in enumerate(unplaced_items, 5):
        values = (
            _safe_xlsx_text(row.get("cargo_id")),
            _safe_xlsx_text(row.get("primary_reason_code")),
            _safe_xlsx_text(row.get("reason_code")),
            _safe_xlsx_text(
                "、".join(str(value) for value in row.get("secondary_reason_codes") or [])
            ),
            _safe_xlsx_text("、".join(str(value) for value in row.get("blocking_rules") or [])),
            _safe_xlsx_text(
                "、".join(str(value) for value in row.get("attempted_vehicle_ids") or [])
            ),
            _safe_xlsx_text(row.get("reason_source")),
            _safe_xlsx_text(row.get("reason_confidence")),
            _safe_xlsx_text(row.get("recommended_action_code")),
            _safe_xlsx_text(row.get("recommended_action")),
        )
        for column, value in enumerate(values, 1):
            cell = unplaced_sheet.cell(row_index, column, value)
            cell.font = Font(name="Microsoft YaHei", size=9, color="1F2937")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            if row_index % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="FFF7ED")
        unplaced_sheet.row_dimensions[row_index].height = 42
    unplaced_final_row = max(unplaced_sheet.max_row, 4)
    unplaced_sheet.auto_filter.ref = f"A4:{unplaced_last_column}{unplaced_final_row}"
    unplaced_sheet.freeze_panes = "A5"
    for index, width in enumerate((20, 22, 18, 24, 18, 32, 16, 16, 22, 64), 1):
        unplaced_sheet.column_dimensions[get_column_letter(index)].width = width
    unplaced_sheet.page_setup.orientation = "landscape"
    unplaced_sheet.page_setup.fitToWidth = 1
    unplaced_sheet.page_setup.fitToHeight = 0
    unplaced_sheet.print_title_rows = "1:4"
    unplaced_sheet.sheet_properties.pageSetUpPr.fitToPage = True
    target.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(target)
    if not target.is_file() or target.stat().st_size < 100:
        raise RuntimeError("loading_detail_xlsx_write_failed")
