"""Read-only operator view model for Phase 2.5/3 decision contracts."""

from __future__ import annotations

from copy import deepcopy
import json
import math
from typing import Any

from src.loadagent.exports.rule_risk_report import RULE_CATALOG


VIEW_VERSION = "phase4-operator-view-v1"

_REASON_LABELS = {
    "vehicle_dimension_impossible": "货物尺寸超过当前车辆能力",
    "vehicle_weight_limit": "单件货物超过车辆载重",
    "vehicle_capacity_exhausted": "当前车辆剩余容量不足",
    "regular_lane_pattern_search_not_proven": "当前时限内已返回安全方案，但尚未证明最优",
    "regular_lane_pattern_lane_length_shortfall": "安全层型所需总车道长度超过当前车队可用长度",
    "regular_lane_pattern_capacity_and_search_gap": "当前车队存在已证明的车道长度缺口，且限时搜索尚未证明最优",
    "floor_only_constraint": "该重货必须落地，但底层空间已占用",
    "protected_top_constraint": "目标位置下方是禁止承载的保护顶面",
    "no_single_space_fit": "剩余空间虽可能有总体积，但没有一块连续空间可容纳",
    "ordering_fit_loss": "货物早期可放，随后关键连续空间被前序货物占用",
    "composite_support_missing": "联合支撑条件可能满足，但系统没有形成可安全放置的位置",
    "candidate_exhausted_collision": "所有已检查的位置都会发生碰撞",
    "candidate_exhausted_support": "所有已检查的位置均未达到支撑要求",
    "no_cargo_placed": "当前车辆与货物未形成安全放置记录",
    "no_safe_plan_within_time_budget": "运行时间已到，尚未找到安全方案",
    "time_budget_exceeded": "运行时间已到，系统尚未完成全部判断",
    "time_budget_exhausted": "运行时间已到，系统尚未完成全部判断",
    "search_budget_exhausted": "搜索工作量已到，系统尚未完成全部判断",
    "input_assumptions_unconfirmed": "输入补全假设尚未确认",
    "input_validation_failed": "输入字段或数据值不符合计算契约",
    "unknown": "现有证据不足，必须人工复核",
}

_PLAN_STATUS_LABELS = {
    "complete_safe_plan": "完整安全方案",
    "partial_safe_plan": "部分安全方案",
    "no_safe_placement": "未形成安全放置方案",
    "input_repair_required": "需要修复输入",
    "planner_degraded": "计算结果需要复核",
    "system_failure": "系统故障",
    "complete": "完整安全方案",
    "partial": "部分安全方案",
    "blocked": "已阻断",
}

_RISK_STATUS_LABELS = {
    "fail": "必须处理，当前方案不能直接执行",
    "warning": "可以继续，但建议检查",
    "manual_review": "需要现场人员确认",
    "not_evaluated": "系统尚未完成判断",
    "pass": "本次检查已通过",
    "not_applicable": "当前不适用",
}

_UNPLACED_EVALUATION_LABELS = {
    "time_budget_exceeded": "系统尚未完成判断（运行时间已到）",
    "time_budget_exhausted": "系统尚未完成判断（运行时间已到）",
    "search_budget_exhausted": "系统尚未完成判断（搜索工作量已到）",
    "candidate_search_budget_exhausted": "系统尚未完成判断（搜索工作量已到）",
    "not_evaluated": "系统尚未完成判断",
    "not_fully_evaluated": "系统尚未完成判断",
}

_VEHICLE_TYPE_LABELS = {
    "box_truck": "厢式货车",
    "split-small": "小型厢式货车（演示车型）",
}


def format_elapsed_hms(value: object) -> str:
    """Format an authoritative elapsed-seconds fact without starting a new timer."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "未提供"
    seconds = float(value)
    if not math.isfinite(seconds) or seconds < 0:
        return "未提供"
    hours = int(seconds // 3600)
    minutes = int((seconds - hours * 3600) // 60)
    remaining = seconds - hours * 3600 - minutes * 60
    second_text = f"{remaining:.2f}".rstrip("0").rstrip(".")
    return f"{hours}h {minutes}min {second_text}s"


def risk_status_label(status: object) -> str:
    """Return the field-facing label for a recorded rule status."""
    return _RISK_STATUS_LABELS.get(str(status), "状态记录未标准化，需要人工复核")


def vehicle_type_label(value: object) -> str:
    """Keep readable vehicle names in operator-facing outputs without altering source facts."""
    text = str(value or "").strip()
    if not text:
        return "车型未提供"
    if text in _VEHICLE_TYPE_LABELS:
        return _VEHICLE_TYPE_LABELS[text]
    if any("\u4e00" <= char <= "\u9fff" for char in text):
        return text
    return "已记录车型（技术追溯可查）"


def unplaced_reason_label(reason: object) -> str:
    """Translate only recorded, deterministic unplaced-reason codes."""
    return _REASON_LABELS.get(str(reason), "原因证据不足，需人工复核")


def unplaced_evaluation_label(reason: object) -> str:
    """Keep an incomplete evaluation distinct from a recorded placement reason."""
    return _UNPLACED_EVALUATION_LABELS.get(
        str(reason),
        "当前方案已记录未装原因；不代表其他方案一定不能装",
    )


def build_unplaced_cause_summary(
    metrics: dict | None,
    *,
    total_cargo_count: int,
    placed_count: int,
    unplaced_count: int,
) -> dict:
    """Summarize solver-level evidence without assigning causes to cargo IDs.

    A lower bound and a search gap are only meaningful when they reconcile to
    the current result. This deliberately refuses to label an old or partial
    result as physically infeasible.
    """
    metrics = metrics if isinstance(metrics, dict) else {}
    values = {}
    for key in (
        "proven_unplaced_count_lower_bound",
        "unproven_search_gap_count",
        "fulfillment_placed_upper_bound",
        "minimum_total_lane_length_cm",
        "available_total_lane_length_cm",
        "lane_length_shortfall_cm",
    ):
        value = metrics.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            values[key] = None
        elif not math.isfinite(float(value)) or float(value) < 0:
            values[key] = None
        else:
            values[key] = int(value) if float(value).is_integer() else float(value)
    total = int(total_cargo_count) if isinstance(total_cargo_count, int) else -1
    placed = int(placed_count) if isinstance(placed_count, int) else -1
    unplaced = int(unplaced_count) if isinstance(unplaced_count, int) else -1
    lower = values["proven_unplaced_count_lower_bound"]
    gap = values["unproven_search_gap_count"]
    upper = values["fulfillment_placed_upper_bound"]
    reconciled = (
        total >= 0
        and placed >= 0
        and unplaced >= 0
        and placed + unplaced == total
        and isinstance(lower, int)
        and isinstance(gap, int)
        and lower >= 0
        and gap >= 0
        and lower + gap == unplaced
        and isinstance(upper, int)
        and upper == placed + gap
        and upper <= total
    )
    lane_shortfall = values["lane_length_shortfall_cm"]
    lane_proven = (
        isinstance(lane_shortfall, (int, float))
        and lane_shortfall > 0
        and isinstance(values["minimum_total_lane_length_cm"], (int, float))
        and isinstance(values["available_total_lane_length_cm"], (int, float))
    )
    if reconciled:
        message = (
            f"当前未装 {unplaced} 件中，至少 {lower} 件对应已证明的车道/容量下界，"
            f"另有 {gap} 件属于当前搜索差距；不能把后者判定为物理不可行。"
        )
    else:
        message = "求解器未提供与当前未装总数一致的上下界，不能用于解释当前未装总数。"
    return {
        "available": bool(reconciled),
        "counts_reconciled": bool(reconciled),
        "per_cargo_assignment_proven": False,
        "proven_capacity_shortfall_lower_bound": lower if reconciled else None,
        "unproven_search_gap_count": gap if reconciled else None,
        "fulfillment_placed_upper_bound": upper if reconciled else None,
        "lane_length_shortfall_proven": lane_proven,
        "minimum_total_lane_length_cm": values["minimum_total_lane_length_cm"],
        "available_total_lane_length_cm": values["available_total_lane_length_cm"],
        "lane_length_shortfall_cm": lane_shortfall,
        "message": message,
    }


def _json_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False))


def _finite_or_none(value: Any) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(float(value)) else None


def build_blocked_plan_view(result: dict) -> dict:
    """Build deterministic operator-facing evidence for a blocked workflow."""
    plan = (
        result.get("simple_vehicle_plan")
        if isinstance(result.get("simple_vehicle_plan"), dict)
        else {}
    )
    errors = result.get("errors") if isinstance(result.get("errors"), list) else []
    first_error = errors[0] if errors and isinstance(errors[0], dict) else {}
    error_code = str(plan.get("error_code") or first_error.get("code") or "unknown")
    if error_code == "all_candidates_rejected_by_safety_rules":
        headline = "方案计算已完成，但所有已检查方案都未通过安全检查"
        summary = (
            "系统已完成计算，但每个已检查方案都有必须处理的安全问题，因此没有可直接执行的装车方案。"
        )
    elif error_code == "no_safe_plan_within_time_budget":
        headline = "时间已到，尚未得到可直接执行的装车方案"
        summary = (
            "本次限时计算已停止；系统不能据此证明所有车辆和货物都不可行，当前没有可直接执行结果。"
        )
    elif error_code == "no_capacity_feasible_fleet":
        headline = "当前可用车辆没有形成满足基础容量条件的组合"
        summary = "请增加可用车辆，或选择容积、载重更大的车型后重新计算。"
    elif error_code == "planner_execution_failed":
        headline = "系统计算未完成，未得到可校验的结果"
        summary = "本次失败属于计算执行异常，不代表货物一定无法装载。"
    elif error_code == "input_validation_failed":
        headline = "输入数据未通过校验，尚未进入系统计算"
        summary = "请先修正页面显示的货物或车辆数据问题，再重新计算。"
    else:
        headline = "当前订单未生成可执行装车方案"
        summary = "系统没有产生可执行装车方案。请按页面提示修正数据或人工复核；技术详情仅供排查。"

    rule_rows = []
    for failure in plan.get("rule_failures") or []:
        if not isinstance(failure, dict):
            continue
        cargo_ids = failure.get("cargo_ids") or []
        if not isinstance(cargo_ids, list):
            cargo_ids = [cargo_ids]
        rule_rows.append(
            {
                "阻断检查项": str(failure.get("rule_name_zh") or "安全检查未通过"),
                "涉及车辆": str(failure.get("vehicle_id") or "未提供"),
                "涉及货物": "、".join(str(item) for item in cargo_ids if str(item)) or "未提供",
                "具体原因": str(failure.get("reason_zh") or "该方案未通过安全检查。"),
                "处理建议": str(failure.get("recommendation_zh") or "请人工复核。"),
            }
        )
    metrics = {
        "已检查方案": int(plan.get("completed_candidate_count", 0) or 0),
        "未通过安全检查": int(plan.get("completed_unsafe_candidate_count", 0) or 0),
        "是否因时间停止": "是" if plan.get("time_budget_exhausted") else "否",
        "可直接执行方案": "已找到" if plan.get("safe_incumbent_found") else "未找到",
        "配载计算时长": format_elapsed_hms(plan.get("elapsed")),
    }
    technical = {
        "error_code": error_code,
        "geometry_completed": bool(plan.get("geometry_completed")),
        "completed_post_check": bool(plan.get("completed_post_check")),
        "time_budget_exhausted": bool(plan.get("time_budget_exhausted")),
        "safe_incumbent_found": bool(plan.get("safe_incumbent_found")),
        "completed_candidate_count": metrics["已检查方案"],
        "completed_unsafe_candidate_count": metrics["未通过安全检查"],
        "rejected_candidate_count": int(plan.get("rejected_candidate_count", 0) or 0),
        "blocking_rules": list(plan.get("blocking_rules") or []),
        "elapsed": _finite_or_none(plan.get("elapsed")),
        "raw_errors": deepcopy(errors),
    }
    return _json_copy(
        {
            "headline": headline,
            "summary": summary,
            "metrics": metrics,
            "rule_failure_rows": rule_rows,
            "technical": technical,
        }
    )


def _display_status(decision: dict) -> str:
    if decision["status"] == "blocked":
        return "blocked"
    if int(decision["unplaced_count"]) > 0:
        return "partial"
    if bool(decision["commercial_score_summary"]["complete"]):
        return "complete"
    return str(decision["status"])


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _ratio(value: object) -> float | None:
    number = _number(value)
    if number is None or number < 0:
        return None
    return number / 100 if number > 1 and number <= 100 else number


def _count(value: object) -> int:
    number = _number(value)
    return max(int(number or 0), 0)


def _placement_volume(placement_rows: list[dict]) -> float:
    """Return the volume represented by recorded placement dimensions (cm3)."""
    total = 0.0
    for row in placement_rows:
        if not isinstance(row, dict):
            continue
        dimensions = tuple(_number(row.get(key)) for key in ("dim_x", "dim_y", "dim_z"))
        if all(value is not None and value >= 0 for value in dimensions):
            total += dimensions[0] * dimensions[1] * dimensions[2]
    return total


def _vehicle_capacity_volume(vehicle_rows: list[dict]) -> float:
    """Return the total selected-vehicle capacity represented by dimensions (cm3)."""
    total = 0.0
    for row in vehicle_rows:
        if not isinstance(row, dict):
            continue
        dimensions = tuple(
            _number(row.get(key))
            for key in ("inner_length_cm", "inner_width_cm", "inner_height_cm")
        )
        if all(value is not None and value > 0 for value in dimensions):
            total += dimensions[0] * dimensions[1] * dimensions[2]
    return total


def _vehicle_utilization_rows(
    selected_vehicle_ids: list[str],
    vehicle_rows: list[dict],
    placement_rows: list[dict],
    metrics: dict,
    visualization_rows: list[dict] | None = None,
) -> list[dict]:
    """Derive display facts from coordinates first, with recorded metrics as fallback."""
    single_vehicle_weight_utilization = (
        _ratio(metrics.get("weight_utilization"))
        if len(selected_vehicle_ids) == 1 and placement_rows
        else None
    )
    vehicle_by_id = {
        str(row.get("vehicle_id")): row
        for row in vehicle_rows
        if isinstance(row, dict) and row.get("vehicle_id") is not None
    }
    per_vehicle_metrics = {
        str(row.get("vehicle_id")): row
        for row in (metrics.get("per_vehicle_utilization") or [])
        if isinstance(row, dict) and row.get("vehicle_id") is not None
    }
    visualization_by_id = {
        str(row.get("vehicle_id")): row
        for row in (visualization_rows or [])
        if isinstance(row, dict) and row.get("vehicle_id") is not None
    }
    placements_by_vehicle: dict[str, list[dict]] = {}
    for row in placement_rows:
        if not isinstance(row, dict) or row.get("vehicle_id") is None:
            continue
        placements_by_vehicle.setdefault(str(row["vehicle_id"]), []).append(row)

    rows = []
    for vehicle_id in selected_vehicle_ids:
        visualization_vehicle = visualization_by_id.get(vehicle_id, {})
        vehicle = {**visualization_vehicle, **vehicle_by_id.get(vehicle_id, {})}
        placed = placements_by_vehicle.get(vehicle_id, [])
        capacity = (
            _number(vehicle.get("inner_length_cm")),
            _number(vehicle.get("inner_width_cm")),
            _number(vehicle.get("inner_height_cm")),
        )
        capacity_volume = None
        if all(value is not None and value > 0 for value in capacity):
            capacity_volume = capacity[0] * capacity[1] * capacity[2]
        loaded_volume = sum(
            max(_number(item.get("dim_x")) or 0, 0)
            * max(_number(item.get("dim_y")) or 0, 0)
            * max(_number(item.get("dim_z")) or 0, 0)
            for item in placed
        )
        recorded = per_vehicle_metrics.get(vehicle_id, {})
        recorded_volume_utilization = _ratio(recorded.get("volume_utilization"))
        # Coordinates are authoritative for the display. A stale planning
        # ratio must not turn an empty/partial vehicle into a false 100%.
        if capacity_volume:
            volume_utilization = loaded_volume / capacity_volume
        else:
            volume_utilization = recorded_volume_utilization
        recorded_weight_utilization = _ratio(recorded.get("weight_utilization"))
        weight_utilization = recorded_weight_utilization
        if not placed and capacity_volume:
            # A selected standby vehicle has no loaded weight, regardless of
            # a stale aggregate metric in the candidate audit.
            weight_utilization = 0.0
        elif weight_utilization is None:
            loaded_weight = _number(recorded.get("loaded_weight_kg"))
            visualization_boxes = [
                row for row in visualization_vehicle.get("boxes") or [] if isinstance(row, dict)
            ]
            visualization_weights = [_number(row.get("weight_kg")) for row in visualization_boxes]
            if (
                loaded_weight is None
                and visualization_boxes
                and all(value is not None and value >= 0 for value in visualization_weights)
            ):
                loaded_weight = sum(visualization_weights)
            max_weight = _number(vehicle.get("max_weight_kg"))
            if loaded_weight is not None and max_weight and max_weight > 0:
                weight_utilization = loaded_weight / max_weight
        if weight_utilization is None and single_vehicle_weight_utilization is not None:
            weight_utilization = single_vehicle_weight_utilization
        rows.append(
            {
                "vehicle_id": vehicle_id,
                "vehicle_type": vehicle_type_label(vehicle.get("vehicle_type")),
                "placed_count": len(placed),
                "volume_utilization": volume_utilization,
                "recorded_volume_utilization": recorded_volume_utilization,
                "volume_utilization_source": (
                    "placement_geometry" if capacity_volume else "recorded_metric"
                ),
                "volume_utilization_discrepancy": (
                    abs(recorded_volume_utilization - volume_utilization)
                    if recorded_volume_utilization is not None and volume_utilization is not None
                    else None
                ),
                "weight_utilization": weight_utilization,
                "weight_utilization_available": weight_utilization is not None,
                "weight_utilization_note": (
                    "已由当前决策包的重量记录计算"
                    if weight_utilization is not None
                    else "当前决策包未保留逐车重量分布，不等于 0"
                ),
            }
        )
    return rows


def build_operator_presentation(decision: dict) -> dict:
    """Build one read-only, user-facing summary from the authoritative package."""
    commercial_package = decision.get("contract_version") == "commercial-prototype-v1"
    operational = decision.get("operational_decision") if commercial_package else decision
    operational = operational if isinstance(operational, dict) else {}
    if commercial_package:
        plan_type = str(decision.get("plan_type") or "none")
        display_status = {
            "complete_safe_plan": "complete",
            "partial_safe_plan": "partial",
            "no_safe_placement": "blocked",
        }.get(plan_type, "blocked")
        if not decision.get("executable"):
            display_status = "blocked"
        placement_rows = [row for row in decision.get("result_df") or [] if isinstance(row, dict)]
        unplaced_rows = [row for row in decision.get("unplaced_df") or [] if isinstance(row, dict)]
        vehicle_rows = [row for row in decision.get("vehicle_plan") or [] if isinstance(row, dict)]
        risk_summary = decision.get("risk_summary") or {}
        status = str(decision.get("status") or "system_failure")
        executable = bool(decision.get("executable"))
        if not executable and status in {"complete_safe_plan", "partial_safe_plan"}:
            status = "planner_degraded"
    else:
        plan_type = (
            "complete_safe_plan" if _display_status(decision) == "complete" else "partial_safe_plan"
        )
        display_status = _display_status(decision)
        placement_rows = [
            row for row in operational.get("operation_sequence") or [] if isinstance(row, dict)
        ]
        unplaced_rows = [row for row in operational.get("unplaced") or [] if isinstance(row, dict)]
        vehicle_rows = [
            row for row in operational.get("selected_vehicles") or [] if isinstance(row, dict)
        ]
        risk_summary = {
            "hard_fail_count": decision.get("hard_fail_count", 0),
            "warning_count": 0,
            "manual_review_count": 0,
            "not_evaluated_count": 0,
        }
        status = str(decision.get("status") or "system_failure")
        executable = bool((operational.get("commercial_score_summary") or {}).get("executable"))

    metrics = operational.get("metrics") if isinstance(operational.get("metrics"), dict) else {}
    if commercial_package and not executable:
        metrics = {}
    selected_vehicle_ids = (
        []
        if commercial_package
        else [str(value) for value in operational.get("selected_vehicle_ids") or [] if str(value)]
    )
    if not selected_vehicle_ids:
        selected_vehicle_ids = [
            str(row.get("vehicle_id"))
            for row in vehicle_rows
            if row.get("vehicle_id") is not None and row.get("selected", True)
        ]
    if not selected_vehicle_ids:
        selected_vehicle_ids = list(
            dict.fromkeys(
                str(row.get("vehicle_id"))
                for row in placement_rows
                if row.get("vehicle_id") is not None
            )
        )
    recorded_volume_utilization = _ratio(metrics.get("volume_utilization"))
    recorded_weight_utilization = _ratio(metrics.get("weight_utilization"))
    placement_volume = _placement_volume(placement_rows)
    selected_vehicle_rows = [
        row
        for row in vehicle_rows
        if isinstance(row, dict) and str(row.get("vehicle_id")) in set(selected_vehicle_ids)
    ]
    capacity_volume = _vehicle_capacity_volume(selected_vehicle_rows)
    if capacity_volume:
        # A partial plan is allowed to be displayed, but its utilization must
        # be the measured placed volume divided by the actually selected fleet.
        volume_utilization = placement_volume / capacity_volume
        volume_utilization_source = "placement_geometry"
    else:
        volume_utilization = recorded_volume_utilization
        volume_utilization_source = "recorded_metric"
    if not placement_rows and capacity_volume:
        volume_utilization = 0.0
        volume_utilization_source = "placement_geometry"
    weight_utilization = recorded_weight_utilization
    if not placement_rows and selected_vehicle_rows:
        weight_utilization = 0.0
    hard_fail_count = _count(risk_summary.get("hard_fail_count"))
    warning_count = _count(risk_summary.get("warning_count"))
    manual_review_count = _count(risk_summary.get("manual_review_count"))
    not_evaluated_count = _count(risk_summary.get("not_evaluated_count"))
    unplaced_cause_summary = build_unplaced_cause_summary(
        metrics,
        total_cargo_count=len(placement_rows) + len(unplaced_rows),
        placed_count=len(placement_rows),
        unplaced_count=len(unplaced_rows),
    )
    vehicle_rows_display = _vehicle_utilization_rows(
        selected_vehicle_ids,
        vehicle_rows,
        placement_rows,
        metrics,
        list((decision.get("visualization") or {}).get("vehicles") or []),
    )

    if commercial_package and not executable:
        sequence_rows = placement_rows
    else:
        sequence_rows = [
            row for row in operational.get("operation_sequence") or [] if isinstance(row, dict)
        ] or placement_rows
    ordered_rows = list(enumerate(sequence_rows, 1))
    ordered_rows.sort(
        key=lambda item: (
            _number(item[1].get("step_no")) or _number(item[1].get("load_seq")) or item[0],
            item[0],
        )
    )
    tail_vehicle_id = (
        str(ordered_rows[-1][1].get("vehicle_id"))
        if ordered_rows and ordered_rows[-1][1].get("vehicle_id") is not None
        else (selected_vehicle_ids[-1] if selected_vehicle_ids else None)
    )
    tail = next((row for row in vehicle_rows_display if row["vehicle_id"] == tail_vehicle_id), None)
    if len(selected_vehicle_ids) <= 1:
        tail_message = "单车方案，不存在尾车。"
    elif tail is None:
        tail_message = "未能从当前决策包识别尾车。"
    elif tail["volume_utilization"] is None:
        tail_message = f"尾车 {tail_vehicle_id} 已装 {tail['placed_count']} 件；空间利用率未提供。"
    else:
        tail_message = (
            f"尾车 {tail_vehicle_id} 已装 {tail['placed_count']} 件，"
            f"空间利用率 {tail['volume_utilization']:.1%}；{tail['weight_utilization_note']}。"
        )

    complete = display_status == "complete"
    planner_degraded = status == "planner_degraded"
    direct_execution_ready = (
        executable
        and complete
        and hard_fail_count == 0
        and manual_review_count == 0
        and not_evaluated_count == 0
        and not planner_degraded
    )
    if hard_fail_count:
        execution_message = "必须处理：当前方案不能直接执行。"
    elif not_evaluated_count:
        execution_message = "系统尚未完成判断：当前方案不能直接执行。"
    elif not executable:
        execution_message = "当前方案不能直接执行。"
    elif planner_degraded:
        execution_message = (
            "已生成完整坐标，但计算结果处于降级状态；请复核后重新规划，不得直接执行或现场放行。"
        )
    elif not complete:
        execution_message = "当前只形成部分装载；未装货物不能随当前方案一并发运。"
    elif manual_review_count:
        execution_message = "需要现场人员确认后再执行。"
    else:
        execution_message = "当前装车清单可用于执行；仍需完成正式审核流程。"

    limitations = []
    if hard_fail_count:
        limitations.append(f"必须处理 {hard_fail_count} 项规则失败")
    if manual_review_count:
        limitations.append(f"需要现场人员确认 {manual_review_count} 项")
    if not_evaluated_count:
        limitations.append(f"系统尚未完成判断 {not_evaluated_count} 项")
    if planner_degraded:
        limitations.append("计算结果处于降级状态，不能作为直接执行依据")
    reason_labels = list(
        dict.fromkeys(
            unplaced_reason_label(row.get("primary_reason_code", row.get("primary_reason")))
            for row in unplaced_rows
        )
    )
    if reason_labels:
        limitations.append("未装货物的已记录原因：" + "；".join(reason_labels[:3]))
    if not limitations:
        limitations.append("当前决策包未记录必须处理、未完成判断或未装货物。")

    recovery_actions = decision.get("recovery_actions") or operational.get("recovery_actions") or []
    recorded_action = next(
        (
            str(row.get("recommended_action")).strip()
            for row in recovery_actions
            if isinstance(row, dict) and str(row.get("recommended_action") or "").strip()
        ),
        "",
    )
    if recorded_action:
        next_action = recorded_action
    elif hard_fail_count or not_evaluated_count:
        next_action = "先处理“必须处理”或“尚未完成判断”事项，再重新确认当前方案。"
    elif planner_degraded:
        next_action = "复核降级原因和当前坐标；确认后重新规划，不能将本次结果直接用于现场放行。"
    elif unplaced_rows:
        next_action = "查看每件未装货物的已记录原因和处理建议后，再决定是否重新规划。"
    elif manual_review_count:
        next_action = "按规则风险清单完成现场确认，再记录审核结论。"
    else:
        next_action = "按现场装车清单和卸货顺序执行，并完成审核记录。"

    return _json_copy(
        {
            "presentation_version": "operator-presentation-v1",
            "fact_source": "Decision Package",
            "status_label": _PLAN_STATUS_LABELS.get(status, status),
            "display_status": display_status,
            "execution_message": execution_message,
            "direct_execution_ready": direct_execution_ready,
            "review_message": (
                "当前可记录为审核通过；该记录仍不等于发车批准。"
                if direct_execution_ready
                else "当前不能记录为审核通过；请先完成方案、规则和现场确认。"
            ),
            "placed_count": len(placement_rows),
            "unplaced_count": len(unplaced_rows),
            "unplaced_cause_summary": unplaced_cause_summary,
            "vehicle_count": len(selected_vehicle_ids),
            "selected_vehicle_ids": selected_vehicle_ids,
            "volume_utilization": volume_utilization,
            "weight_utilization": weight_utilization,
            "recorded_volume_utilization": recorded_volume_utilization,
            "recorded_weight_utilization": recorded_weight_utilization,
            "volume_utilization_source": volume_utilization_source,
            "volume_utilization_discrepancy": (
                abs(recorded_volume_utilization - volume_utilization)
                if recorded_volume_utilization is not None and volume_utilization is not None
                else None
            ),
            "risk_counts": {
                "hard_fail": hard_fail_count,
                "warning": warning_count,
                "manual_review": manual_review_count,
                "not_evaluated": not_evaluated_count,
            },
            "evaluation_message": (
                f"系统尚未完成判断 {not_evaluated_count} 项；不能把它们当作已通过。"
                if not_evaluated_count
                else "当前方案的规则检查记录未标记为“尚未完成判断”。"
            ),
            "primary_limitations": limitations,
            "next_action": next_action,
            "vehicle_utilization": vehicle_rows_display,
            "tail_vehicle": {
                "vehicle_id": tail_vehicle_id,
                "message": tail_message,
                "volume_utilization": tail.get("volume_utilization") if tail else None,
                "weight_utilization": tail.get("weight_utilization") if tail else None,
            },
        }
    )


def _candidate_rows(decision: dict) -> list[dict]:
    audit = decision.get("candidate_audit") or {}
    chain_audit = isinstance(audit, list) or (
        isinstance(audit, dict) and audit.get("search_method") == "greedy_multi_vehicle_chain"
    )
    rows = (
        audit
        if isinstance(audit, list)
        else (audit.get("vehicle_combination_audit") or audit.get("vehicle_steps") or [])
    )
    selected_vehicle_ids = set(str(item) for item in decision.get("selected_vehicle_ids", []))
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        vehicle_ids = row.get("evaluated_vehicle_ids") or row.get("vehicle_ids") or []
        if isinstance(vehicle_ids, str):
            vehicle_ids = [vehicle_ids]
        if not vehicle_ids and row.get("vehicle_id"):
            vehicle_ids = [row["vehicle_id"]]
        actual_used_vehicle_ids = row.get("selected_vehicle_ids") or vehicle_ids
        if isinstance(actual_used_vehicle_ids, str):
            actual_used_vehicle_ids = [actual_used_vehicle_ids]
        vehicle_ids = [str(item) for item in vehicle_ids]
        actual_used_vehicle_ids = [str(item) for item in actual_used_vehicle_ids]
        standby_vehicle_ids = [
            vehicle_id
            for vehicle_id in vehicle_ids
            if vehicle_id not in set(actual_used_vehicle_ids)
        ]
        volume_utilization = _finite_or_none(row.get("volume_utilization"))
        weight_utilization = _finite_or_none(row.get("weight_utilization"))
        vehicle_cost = _finite_or_none(row.get("vehicle_cost"))
        result.append(
            {
                "vehicle_ids": vehicle_ids,
                "actual_used_vehicle_ids": actual_used_vehicle_ids,
                "standby_vehicle_ids": standby_vehicle_ids,
                "placed_count": int(row.get("placed", row.get("placed_count", 0)) or 0),
                "unplaced_count": int(row.get("unplaced", row.get("unplaced_count", 0)) or 0),
                "complete": int(row.get("unplaced", row.get("unplaced_count", 0)) or 0) == 0,
                "volume_utilization_available": volume_utilization is not None,
                "volume_utilization": volume_utilization,
                "weight_utilization_available": weight_utilization is not None,
                "weight_utilization": weight_utilization,
                "cost_available": vehicle_cost is not None,
                "vehicle_cost": vehicle_cost,
                "selected": bool(row.get("selected", False))
                or (chain_audit and any(str(item) in selected_vehicle_ids for item in vehicle_ids)),
                "decision": str(row.get("decision", "") or ""),
                "rejected_reason": str(row.get("rejected_reason", "") or ""),
                "audit_type": "vehicle_chain_step" if chain_audit else "candidate",
            }
        )
    return result


def build_visualization_model(decision: dict, vehicle_id: str | None = None) -> dict:
    """Expose original operation coordinates without geometric recomputation."""
    selected = [str(item) for item in decision.get("selected_vehicle_ids", [])]
    active = vehicle_id if vehicle_id in selected else (selected[0] if selected else None)
    vehicles = {
        str(row.get("vehicle_id")): row
        for row in decision.get("selected_vehicles", [])
        if isinstance(row, dict) and row.get("vehicle_id")
    }
    vehicle = vehicles.get(active, {}) if active else {}
    boxes = []
    for row in decision.get("operation_sequence", []):
        if active is not None and str(row.get("vehicle_id")) != active:
            continue
        boxes.append(
            {
                key: row.get(key)
                for key in (
                    "step_no",
                    "vehicle_id",
                    "cargo_id",
                    "cargo_name",
                    "load_seq",
                    "unload_seq",
                    "x",
                    "y",
                    "z",
                    "orientation",
                    "dim_x",
                    "dim_y",
                    "dim_z",
                )
            }
        )
    return _json_copy(
        {
            "vehicle_id": active,
            "vehicle": {
                "inner_length_cm": vehicle.get("inner_length_cm"),
                "inner_width_cm": vehicle.get("inner_width_cm"),
                "inner_height_cm": vehicle.get("inner_height_cm"),
            }
            if active
            else None,
            "boxes": boxes,
            "empty": not boxes,
        }
    )


def _message_text(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("message") or item.get("code") or "")
    return str(item)


def _commercial_visualization_model(package: dict, vehicle_id: str | None = None) -> dict:
    visualization = package.get("visualization") or {}
    vehicles = visualization.get("vehicles") or []
    active = next(
        (
            row
            for row in vehicles
            if vehicle_id is not None and str(row.get("vehicle_id")) == str(vehicle_id)
        ),
        vehicles[0] if vehicles else None,
    )
    if active is None:
        return {
            "vehicle_id": None,
            "vehicle": None,
            "boxes": [],
            "empty": True,
            "valid": bool(visualization.get("valid")),
            "validation_errors": deepcopy(visualization.get("validation_errors") or []),
        }
    return _json_copy(
        {
            "vehicle_id": str(active.get("vehicle_id")),
            "vehicle": {
                "inner_length_cm": active.get("inner_length_cm"),
                "inner_width_cm": active.get("inner_width_cm"),
                "inner_height_cm": active.get("inner_height_cm"),
            },
            "boxes": deepcopy(active.get("boxes") or []),
            "empty": not active.get("boxes"),
            "valid": bool(visualization.get("valid")),
            "validation_errors": deepcopy(visualization.get("validation_errors") or []),
            "coordinate_system": deepcopy(visualization.get("coordinate_system") or {}),
        }
    )


def _build_commercial_operator_view(package: dict) -> dict:
    operational = package.get("operational_decision")
    if not isinstance(operational, dict) or operational.get("contract_version") != "phase2.5-v1":
        raise ValueError("missing_operational_decision")
    legacy = build_operator_view(operational)
    placed_count = len(package.get("result_df") or [])
    unplaced_count = len(package.get("unplaced_df") or [])
    cargo_count = placed_count + unplaced_count
    plan_type = str(package.get("plan_type") or "none")
    display_status = {
        "complete_safe_plan": "complete",
        "partial_safe_plan": "partial",
        "no_safe_placement": "blocked",
        "none": "blocked",
    }.get(plan_type, "blocked")
    if not package.get("executable"):
        display_status = "blocked"
    decision_status = str(package.get("status") or "system_failure")
    if not package.get("executable") and decision_status in {
        "complete_safe_plan",
        "partial_safe_plan",
    }:
        decision_status = "planner_degraded"
    public_placement_rows = [row for row in package.get("result_df") or [] if isinstance(row, dict)]
    public_vehicle_rows = [
        row for row in package.get("vehicle_plan") or [] if isinstance(row, dict)
    ]
    placement_rows = (
        [row for row in operational.get("operation_sequence") or [] if isinstance(row, dict)]
        or public_placement_rows
        if package.get("executable")
        else public_placement_rows
    )
    vehicle_rows = (
        [row for row in operational.get("selected_vehicles") or [] if isinstance(row, dict)]
        or public_vehicle_rows
        if package.get("executable")
        else public_vehicle_rows
    )

    unplaced_rows = []
    for row in package.get("unplaced_df") or []:
        cargo_id = str(row.get("cargo_id", ""))
        operational_row = next(
            (
                item
                for item in operational.get("unplaced", [])
                if str(item.get("cargo_id")) == cargo_id
            ),
            {},
        )
        unplaced_rows.append(
            {
                "cargo_id": cargo_id,
                "unload_seq": row.get("unload_seq", operational_row.get("unload_seq")),
                "primary_reason": row.get("primary_reason_code"),
                "secondary_reasons": list(row.get("secondary_reason_codes") or []),
                "category": "safe_partial_recovery"
                if row.get("primary_reason_code") == "hard_rule_recovery"
                else "unplaced",
                "evidence": {
                    "blocking_rules": list(row.get("blocking_rules") or []),
                    "attempted_vehicle_ids": list(row.get("attempted_vehicle_ids") or []),
                },
                "recommendation_code": row.get("recommended_action_code"),
                "recommendation": row.get("recommended_action"),
                "suggested_action": row.get("recommended_action_code"),
            }
        )

    rule_review_rows = []
    for risk in package.get("rule_risk_report") or []:
        if risk.get("status") in {"pass", "not_applicable"}:
            continue
        rule_id = str(risk.get("rule_id") or "")
        catalog = RULE_CATALOG.get(rule_id)
        if catalog is None:
            continue
        rule_review_rows.append(
            {
                "rule_id": rule_id,
                "rule_name": catalog["rule_name"],
                "severity": catalog["severity"],
                "status": risk.get("status"),
                "cargo_id": list(risk.get("cargo_ids") or []),
                "problem": catalog["risk_description"],
                "suggestion": catalog["recommended_action"],
            }
        )

    explanation = (
        operational.get("explanation") if isinstance(operational.get("explanation"), dict) else None
    )
    package_metrics = package.get("metrics")
    if not isinstance(package_metrics, dict):
        package_metrics = {}
    operational_metrics = operational.get("metrics")
    if not isinstance(operational_metrics, dict):
        operational_metrics = {}
    metrics = package_metrics or operational_metrics
    cost = (
        (operational.get("commercial_score_summary") or {}).get("vehicle_cost")
        if package.get("executable")
        else None
    )
    selected_vehicle_ids = (
        list(operational.get("selected_vehicle_ids") or []) if package.get("executable") else []
    )
    if not selected_vehicle_ids:
        selected_vehicle_ids = list(
            dict.fromkeys(
                str(row.get("vehicle_id"))
                for row in vehicle_rows or placement_rows
                if row.get("vehicle_id") is not None
            )
        )
    view = {
        **legacy,
        "decision_contract_version": package["contract_version"],
        "decision_status": decision_status,
        "display_status": display_status,
        "plan_type": plan_type,
        "executable": bool(package.get("executable")),
        "trace_id": package.get("trace_id"),
        "errors": [_message_text(item) for item in package.get("errors") or []],
        "warnings": [_message_text(item) for item in package.get("warnings") or []],
        "counts": {
            "cargo": cargo_count,
            "placed": placed_count,
            "unplaced": unplaced_count,
            "hard_fail": int((package.get("risk_summary") or {}).get("hard_fail_count", 0) or 0),
            "warning": int((package.get("risk_summary") or {}).get("warning_count", 0) or 0),
            "vehicle": len(selected_vehicle_ids),
        },
        "selected_vehicle_ids": selected_vehicle_ids,
        "selected_vehicles": deepcopy(vehicle_rows),
        "commercial": {
            "complete": display_status == "complete",
            "completion_ratio": float(placed_count / cargo_count) if cargo_count else 0.0,
            "volume_utilization": float(metrics.get("volume_utilization", 0) or 0),
            "weight_utilization": float(metrics.get("weight_utilization", 0) or 0),
            "vehicle_count": len(selected_vehicle_ids),
            "cost_available": cost is not None,
            "vehicle_cost": cost,
        },
        "fallbacks": {
            "solver": bool((package.get("candidate_audit") or {}).get("fallback_selected"))
            or package.get("status") == "planner_degraded",
            "explanation": bool(explanation and explanation.get("explanation_fallback_applied")),
        },
        "placed_rows": deepcopy(placement_rows),
        "unplaced_rows": unplaced_rows,
        "unplaced_cause_summary": build_unplaced_cause_summary(
            metrics,
            total_cargo_count=cargo_count,
            placed_count=placed_count,
            unplaced_count=unplaced_count,
        ),
        "candidate_rows": _candidate_rows(operational),
        "rule_review_rows": rule_review_rows,
        "risk_summary": deepcopy(package.get("risk_summary") or {}),
        "presentation": build_operator_presentation(package),
        "rule_risk_report": deepcopy(package.get("rule_risk_report") or []),
        "recovery_actions": deepcopy(package.get("recovery_actions") or []),
        "explanation": deepcopy(explanation),
        "vehicle_filters": selected_vehicle_ids,
        "unload_filters": sorted(
            {
                row.get("unload_seq")
                for rows in (placement_rows, package.get("unplaced_df", []))
                for row in rows
                if row.get("unload_seq") is not None
            }
        ),
        "visualization": _commercial_visualization_model(package),
    }
    return _json_copy(view)


def build_operator_view(decision: dict) -> dict:
    """Organize one authoritative Decision Result without changing any fact."""
    if decision.get("contract_version") == "commercial-prototype-v1":
        return _build_commercial_operator_view(decision)
    if decision.get("contract_version") != "phase2.5-v1":
        raise ValueError("unsupported_decision_contract")
    commercial = decision["commercial_score_summary"]
    explanation = (
        decision.get("explanation") if isinstance(decision.get("explanation"), dict) else None
    )
    diagnoses = {str(row["cargo_id"]): row for row in decision.get("diagnoses", [])}
    unplaced_rows = []
    for row in decision.get("unplaced", []):
        cargo_id = str(row.get("cargo_id", ""))
        diagnosis = diagnoses.get(cargo_id, {})
        recommendation = diagnosis.get("recommendation") or {}
        unplaced_rows.append(
            {
                "cargo_id": cargo_id,
                "unload_seq": row.get("unload_seq"),
                "primary_reason": diagnosis.get("primary_reason"),
                "secondary_reasons": list(diagnosis.get("secondary_reasons") or []),
                "category": diagnosis.get("category"),
                "evidence": deepcopy(diagnosis.get("evidence") or {}),
                "recommendation_code": recommendation.get("recommendation_code"),
                "recommendation": recommendation.get("message"),
                "suggested_action": recommendation.get("suggested_action"),
            }
        )
    cost = commercial.get("vehicle_cost")
    rule_review_rows = []
    for check in decision.get("post_check", []):
        if not isinstance(check, dict) or check.get("status") == "pass":
            continue
        violations = check.get("violations") or []
        if not violations:
            rule_review_rows.append(
                {
                    "rule_id": check.get("rule_id"),
                    "status": check.get("status"),
                    "cargo_id": None,
                    "problem": "该规则需要复核，但未提供逐件明细。",
                    "suggestion": "请查看规则后检原始记录。",
                }
            )
        for violation in violations:
            rule_review_rows.append(
                {
                    "rule_id": check.get("rule_id"),
                    "status": check.get("status"),
                    "cargo_id": violation.get("cargo_id"),
                    "problem": violation.get("problem"),
                    "suggestion": violation.get("suggestion"),
                }
            )
    view = {
        "view_version": VIEW_VERSION,
        "decision_contract_version": decision["contract_version"],
        "decision_status": decision["status"],
        "display_status": _display_status(decision),
        "errors": list(decision.get("errors") or []),
        "warnings": list(decision.get("warnings") or []),
        "counts": {
            "cargo": int(decision["cargo_count"]),
            "placed": int(decision["placed_count"]),
            "unplaced": int(decision["unplaced_count"]),
            "hard_fail": int(decision["hard_fail_count"]),
        },
        "selected_vehicle_ids": list(decision["selected_vehicle_ids"]),
        "selected_vehicles": deepcopy(decision["selected_vehicles"]),
        "commercial": {
            "complete": bool(commercial["complete"]),
            "completion_ratio": commercial["completion_ratio"],
            "volume_utilization": commercial["volume_utilization"],
            "weight_utilization": commercial["weight_utilization"],
            "vehicle_count": commercial["vehicle_count"],
            "cost_available": cost is not None,
            "vehicle_cost": cost,
        },
        "fallbacks": {
            "solver": bool(decision.get("fallback_applied")),
            "explanation": bool(explanation and explanation.get("explanation_fallback_applied")),
        },
        "placed_rows": deepcopy(decision.get("operation_sequence") or []),
        "unplaced_rows": unplaced_rows,
        "candidate_rows": _candidate_rows(decision),
        "rule_review_rows": rule_review_rows,
        "presentation": build_operator_presentation(decision),
        "explanation": deepcopy(explanation),
        "vehicle_filters": list(decision["selected_vehicle_ids"]),
        "unload_filters": sorted(
            {
                row.get("unload_seq")
                for rows in (decision.get("operation_sequence", []), decision.get("unplaced", []))
                for row in rows
                if row.get("unload_seq") is not None
            }
        ),
        "visualization": build_visualization_model(decision),
    }
    return _json_copy(view)


def build_plain_explanation(view: dict, audience: str) -> dict:
    """Translate the grounded view into concise operator-facing language."""
    labels = {
        "dispatcher": "调度员",
        "manager": "管理人员",
        "driver": "司机",
        "operation": "现场工人",
        "reviewer": "审核人员",
    }
    if audience not in labels:
        raise ValueError("unsupported_plain_explanation_audience")
    counts = view["counts"]
    selected = "、".join(view["selected_vehicle_ids"]) or "尚未选车"
    display_status = view["display_status"]
    if display_status == "complete":
        verdict = f"{counts['cargo']} 件货物已全部安排，使用车辆：{selected}。"
    elif display_status == "partial":
        verdict = f"已安排 {counts['placed']} 件，仍有 {counts['unplaced']} 件未装；当前方案不能当作全部完成。"
    else:
        verdict = "本单已阻断，没有可直接执行的装车方案。"

    if view["decision_status"] == "needs_review" and display_status == "complete":
        verdict += " 货物虽已全部安排，但规则后检存在警告，现场仍需复核。"

    focus = {
        "dispatcher": f"先核对车辆 {selected}、未装货原因和卸货顺序，再下发作业。",
        "manager": f"完成率 {view['commercial']['completion_ratio']:.1%}；体积利用率 {view['commercial']['volume_utilization']:.1%}，重量利用率 {view['commercial']['weight_utilization']:.1%}。",
        "driver": "请按装车步骤顺序执行；坐标和放置方向来自当前方案记录，不要在现场自行改位。",
        "operation": "请按车辆、步骤号、坐标和姿态逐件核对；遇到不一致立即暂停并复核。",
        "reviewer": "请核对决策状态、规则后检、候选审计和解释证据边界，不要把未评估项当作已通过。",
    }[audience]

    actions = []
    if counts["hard_fail"]:
        actions.append("存在必须处理事项：停止执行并交由调度负责人复核。")
    for row in view["unplaced_rows"]:
        reason = unplaced_reason_label(row.get("primary_reason"))
        recommendation = row.get("recommendation") or "请人工复核该货物。"
        actions.append(f"货物 {row['cargo_id']}：{reason}。处理建议：{recommendation}")
    for row in view.get("rule_review_rows", [])[:5]:
        rule_id = str(row.get("rule_id") or "")
        rule_name = str(
            row.get("rule_name") or RULE_CATALOG.get(rule_id, {}).get("rule_name") or "检查项"
        )
        prefix = rule_name if audience in {"operation", "driver"} else f"{rule_id} · {rule_name}"
        actions.append(
            f"检查项 {prefix}（{risk_status_label(row.get('status'))}）：{row['problem']} 处理建议：{row['suggestion']}"
        )
    remaining_rule_rows = len(view.get("rule_review_rows", [])) - 5
    if remaining_rule_rows > 0:
        actions.append(
            f"另有 {remaining_rule_rows} 条检查记录需要查看，请在结果总览或导出报告中查看。"
        )
    elif view["warnings"] and not view.get("rule_review_rows"):
        actions.append(f"当前还有 {len(view['warnings'])} 项建议检查，请在下发前逐条查看。")
    if not actions:
        actions.append("未发现未装货或必须处理事项；下发前仍应核对车辆和装车清单。")
    explanation = view.get("explanation") or {}
    claims = explanation.get("claims") or []
    claim_priorities = {
        "dispatcher": (
            "decision_status",
            "vehicle_selected",
            "candidate_not_selected",
            "decision_messages",
        ),
        "manager": (
            "decision_status",
            "commercial_summary",
            "vehicle_selected",
            "hard_fail_status",
        ),
        "driver": ("decision_status", "vehicle_selected", "operation_step", "hard_fail_status"),
        "operation": ("decision_status", "vehicle_selected", "operation_step", "hard_fail_status"),
        "reviewer": (
            "decision_status",
            "vehicle_selected",
            "candidate_not_selected",
            "hard_fail_status",
            "solver_fallback_status",
            "decision_messages",
        ),
    }[audience]
    why = []
    for claim_code in claim_priorities:
        limit = (
            3
            if claim_code == "operation_step"
            else 2
            if claim_code == "candidate_not_selected"
            else 1
        )
        for claim in (item for item in claims if item.get("claim_code") == claim_code):
            message = str(claim.get("message") or "").strip()
            if message:
                why.append(message)
            limit -= 1
            if limit == 0:
                break
    return {
        "audience_label": labels[audience],
        "verdict": verdict,
        "focus": focus,
        "actions": actions,
        "why": why,
        "why_boundary": "这些说明只依据最终放置、装卸顺序、规则结果和已记录试算；没有其他位置的完整比较记录时，不能证明当前位置优于所有其他位置。",
        "expression_source": explanation.get("expression_source") or "local_template",
        "technical_claim_count": len((view.get("explanation") or {}).get("claims", [])),
    }


def build_candidate_display_rows(candidate_rows: list[dict]) -> list[dict]:
    """Convert internal candidate audit fields into operator-facing columns."""
    display_rows = []
    for index, row in enumerate(candidate_rows, 1):
        placed = int(row.get("placed_count", 0))
        unplaced = int(row.get("unplaced_count", 0))
        selected = bool(row.get("selected"))
        complete = bool(row.get("complete"))
        evaluated_vehicle_ids = row.get("vehicle_ids") or []
        actual_used_vehicle_ids = row.get("actual_used_vehicle_ids") or evaluated_vehicle_ids
        standby_vehicle_ids = row.get("standby_vehicle_ids") or []
        standby_note = (
            f"；{'、'.join(standby_vehicle_ids)}未实际启用，不计固定成本"
            if standby_vehicle_ids
            else ""
        )
        if row.get("audit_type") == "vehicle_chain_step" and placed > 0:
            conclusion = "接力装载车辆"
            explanation = (
                f"本车装入 {placed} 件，剩余 {unplaced} 件继续交给后续车辆。"
                if unplaced
                else f"本车装入 {placed} 件，并完成本次订单收尾。"
            )
        elif row.get("audit_type") == "vehicle_chain_step":
            conclusion = "未投入使用"
            explanation = "本车未能装入剩余货物，系统继续尝试下一辆车。"
        elif selected:
            conclusion = "✅ 最终采用"
            explanation = f"实际启用{'、'.join(actual_used_vehicle_ids)}{standby_note}；按当前已记录的排序和安全结果，本方案被正式选中。"
        elif complete:
            conclusion = "可完整装载"
            explanation = f"实际启用{'、'.join(actual_used_vehicle_ids)}{standby_note}；同样能装完，但在当前已记录的排序中未被选中。"
        elif placed == 0:
            conclusion = "不可执行"
            explanation = "没有形成有效装载结果。"
        else:
            conclusion = "只能部分装载"
            explanation = f"仍有 {unplaced} 件未装，因此不会压过完整方案。"
        volume = row.get("volume_utilization") if row.get("volume_utilization_available") else None
        weight = row.get("weight_utilization") if row.get("weight_utilization_available") else None
        cost = row.get("vehicle_cost") if row.get("cost_available") else None
        display_rows.append(
            {
                "序号": index,
                "试算车辆范围": " + ".join(evaluated_vehicle_ids) or "未记录",
                "实际启用车辆": " + ".join(actual_used_vehicle_ids) or "未记录",
                "未启用备用车": " + ".join(standby_vehicle_ids) or "无",
                "装载结果": f"{placed}/{placed + unplaced} 件",
                "方案结论": conclusion,
                "体积利用率": f"{float(volume):.1%}" if volume is not None else "未提供",
                "重量利用率": f"{float(weight):.1%}" if weight is not None else "未提供",
                "演示固定成本（非报价）": f"{float(cost):,.0f} 元"
                if cost is not None
                else "未提供",
                "说明": explanation,
            }
        )
    return display_rows


def build_placed_display_rows(rows: list[dict]) -> list[dict]:
    """Present operation-sequence facts in loading-crew language."""
    orientation_labels = {
        0: "按原始方向放置",
        1: "长宽互换后放置",
        2: "按系统指定方向放置（宽边朝上）",
        3: "按系统指定方向放置（宽边朝上）",
        4: "按系统指定方向放置（长边朝上）",
        5: "按系统指定方向放置（长边朝上）",
    }
    return [
        {
            "装车顺序": row.get("step_no"),
            "车辆": row.get("vehicle_id"),
            "货物编号": row.get("cargo_id"),
            "货物名称": row.get("cargo_name") or "未提供",
            "卸货顺序": row.get("unload_seq"),
            "放置坐标（厘米）": f"({row.get('x')}, {row.get('y')}, {row.get('z')})",
            "实际占用尺寸（长×宽×高/厘米）": f"{row.get('dim_x')} × {row.get('dim_y')} × {row.get('dim_z')}",
            "放置姿态": orientation_labels.get(row.get("orientation"), "请按系统指定方向放置"),
        }
        for row in rows
    ]


def build_unplaced_display_rows(rows: list[dict]) -> list[dict]:
    """Present deterministic diagnoses without exposing taxonomy internals."""
    return [
        {
            "货物编号": row.get("cargo_id"),
            "卸货顺序": row.get("unload_seq") if row.get("unload_seq") is not None else "未提供",
            "未装主因": unplaced_reason_label(row.get("primary_reason")),
            "判断状态": unplaced_evaluation_label(row.get("primary_reason")),
            "处理建议": row.get("recommendation") or "请人工复核该货物。",
        }
        for row in rows
    ]
