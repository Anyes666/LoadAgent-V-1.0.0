# -*- coding: utf-8 -*-
"""Decision-support output builders for LoadAgent.

This module turns computed loading plans into worker-facing, deterministic
outputs. It does not calculate placements or change algorithm decisions.
"""

from __future__ import annotations

import csv
import io
from typing import Any, Dict, List


OBJECTIVE_MODE_LABELS = {
    "balanced": "均衡模式",
    "space_first": "空间利用率优先",
    "delivery_first": "配送时效优先",
    "damage_first": "货损风险优先",
}


def _clamp_float(value: Any, default: float, min_value: float, max_value: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(min_value, min(max_value, number))


def normalize_decision_parameters(raw: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Normalize user-facing decision parameters.

    These parameters document the selected decision mode and acceptance
    thresholds. They do not replace the deterministic packing algorithm.
    """
    data = dict(raw or {})
    objective_mode = str(data.get("objective_mode") or "balanced")
    if objective_mode not in OBJECTIVE_MODE_LABELS:
        objective_mode = "balanced"

    return {
        "objective_mode": objective_mode,
        "objective_label": OBJECTIVE_MODE_LABELS[objective_mode],
        "target_volume_utilization": _clamp_float(
            data.get("target_volume_utilization"), 60.0, 0.0, 100.0
        ),
        "target_weight_utilization": _clamp_float(
            data.get("target_weight_utilization"), 50.0, 0.0, 100.0
        ),
        "max_generation_seconds": _clamp_float(
            data.get("max_generation_seconds"), 30.0, 1.0, 600.0
        ),
        "allow_overflow_vehicle": bool(data.get("allow_overflow_vehicle", True)),
    }


def build_parameter_summary(parameters: Dict[str, Any] | None = None) -> Dict[str, str]:
    """Build a visible confirmation summary for the current parameters."""
    params = normalize_decision_parameters(parameters)
    standard = (
        f"目标体积利用率 >= {params['target_volume_utilization']:.1f}%，"
        f"目标重量利用率 >= {params['target_weight_utilization']:.1f}%，"
        f"方案生成耗时 <= {params['max_generation_seconds']:.1f} 秒。"
    )
    overflow = "允许生成补充车辆承接溢出货物" if params["allow_overflow_vehicle"] else "不允许自动补充车辆"
    return {
        "objective_mode": f"{params['objective_mode']}（{params['objective_label']}）",
        "acceptance_standard": standard,
        "overflow_policy": overflow,
        "message": (
            f"参数确认完成：{params['objective_label']}；{standard}"
            f"{overflow}。"
        ),
    }


def build_decision_metrics(
    plans: List[Any],
    parameters: Dict[str, Any] | None = None,
    generation_seconds: float | None = None,
    data_warning_count: int = 0,
) -> Dict[str, Any]:
    """Compute deterministic system-level metrics for plan validation."""
    params = normalize_decision_parameters(parameters)
    plan_list = list(plans or [])
    vehicle_count = len(plan_list)
    placed_count = sum(len(getattr(plan, "placed_items", []) or []) for plan in plan_list)
    unplaced_count = sum(len(getattr(plan, "unplaced_items", []) or []) for plan in plan_list)
    total_count = placed_count + unplaced_count
    completion_rate = (placed_count / total_count * 100) if total_count else 0.0
    avg_volume = (
        sum(float(getattr(plan, "volume_utilization", 0) or 0) for plan in plan_list) / vehicle_count
        if vehicle_count else 0.0
    )
    avg_weight = (
        sum(float(getattr(plan, "weight_utilization", 0) or 0) for plan in plan_list) / vehicle_count
        if vehicle_count else 0.0
    )
    risk_items = [risk for plan in plan_list for risk in (getattr(plan, "risks", []) or [])]
    danger_count = sum(1 for risk in risk_items if str(getattr(risk, "level", "")).upper() == "DANGER")
    warning_count = sum(1 for risk in risk_items if str(getattr(risk, "level", "")).upper() == "WARNING")
    elapsed = float(generation_seconds or 0.0)

    checks = [
        unplaced_count == 0,
        avg_volume >= params["target_volume_utilization"] if vehicle_count else False,
        avg_weight >= params["target_weight_utilization"] if vehicle_count else False,
        elapsed <= params["max_generation_seconds"] if generation_seconds is not None else True,
        danger_count == 0,
    ]
    passed = all(checks)

    rows = [
        {"metric": "车辆数", "value": str(vehicle_count), "standard": "按方案输出", "status": "通过" if vehicle_count else "待生成"},
        {"metric": "已装件数", "value": str(placed_count), "standard": "越高越好", "status": "通过" if placed_count else "待生成"},
        {"metric": "未装件数", "value": str(unplaced_count), "standard": "必须为 0 或给出原因", "status": "通过" if unplaced_count == 0 else "需处理"},
        {"metric": "装载完成率", "value": f"{completion_rate:.1f}%", "standard": "目标 100%", "status": "通过" if unplaced_count == 0 else "需处理"},
        {"metric": "平均体积利用率", "value": f"{avg_volume:.1f}%", "standard": f">= {params['target_volume_utilization']:.1f}%", "status": "通过" if avg_volume >= params["target_volume_utilization"] else "未达标"},
        {"metric": "平均重量利用率", "value": f"{avg_weight:.1f}%", "standard": f">= {params['target_weight_utilization']:.1f}%", "status": "通过" if avg_weight >= params["target_weight_utilization"] else "未达标"},
        {"metric": "危险风险数", "value": str(danger_count), "standard": "必须为 0", "status": "通过" if danger_count == 0 else "需处理"},
        {"metric": "警告风险数", "value": str(warning_count), "standard": "允许但需复核", "status": "复核" if warning_count else "通过"},
        {"metric": "数据提示数", "value": str(int(data_warning_count)), "standard": "允许但需复核", "status": "复核" if data_warning_count else "通过"},
        {"metric": "方案生成耗时", "value": f"{elapsed:.2f} 秒", "standard": f"<= {params['max_generation_seconds']:.1f} 秒", "status": "通过" if elapsed <= params["max_generation_seconds"] else "超时"},
    ]

    return {
        "summary": {
            "vehicle_count": vehicle_count,
            "placed_count": placed_count,
            "unplaced_count": unplaced_count,
            "completion_rate": round(completion_rate, 1),
            "avg_volume_utilization": round(avg_volume, 1),
            "avg_weight_utilization": round(avg_weight, 1),
            "danger_risk_count": danger_count,
            "warning_risk_count": warning_count,
            "data_warning_count": int(data_warning_count),
            "generation_seconds": round(elapsed, 2),
        },
        "acceptance": {
            "passed": passed,
            "message": "系统验收指标通过。" if passed else "系统验收指标存在未达标项，请复核。",
        },
        "rows": rows,
    }


def build_data_check_summary(
    import_result: Dict[str, Any] | None,
    cargo_count: int = 0,
) -> Dict[str, Any]:
    """Summarize import/data-check status for the decision-support page."""
    result = import_result or {}
    warnings = list(result.get("warnings", []) or [])
    field_mapping = dict(result.get("field_mapping", {}) or {})
    success = bool(result.get("success", cargo_count > 0))
    status = "ok" if success and cargo_count > 0 else "blocked"
    message = (
        f"数据体检完成：识别到 {cargo_count} 类货物，"
        f"{'可继续配载' if status == 'ok' else '暂不建议继续配载'}。"
    )
    if warnings:
        message += f" 发现 {len(warnings)} 条提示，请在现场复核。"

    return {
        "status": status,
        "cargo_count": cargo_count,
        "format_detected": str(result.get("format_detected") or "unknown"),
        "confidence": float(result.get("confidence") or 0),
        "warning_count": len(warnings),
        "warnings": [str(warn) for warn in warnings],
        "stats": dict(result.get("stats", {}) or {}),
        "field_mapping": field_mapping,
        "mapped_field_count": len(field_mapping),
        "message": message,
    }


def build_planning_failure_summary(planning_result: Dict[str, Any] | None) -> Dict[str, Any]:
    """Translate a structured Planner failure into deterministic user-facing text."""
    result = planning_result or {}
    status = str(result.get("status") or "blocked")
    errors = [str(item) for item in (result.get("errors") or [])]
    unplaced = result.get("unplaced_df")
    if unplaced is None:
        unplaced = result.get("unplaced")
    if unplaced is None:
        unplaced = []
    try:
        unplaced_count = len(unplaced)
    except TypeError:
        unplaced_count = 0
    audit = result.get("candidate_audit") or {}
    if not isinstance(audit, dict):
        audit = {}
    failure_stage = str(audit.get("failure_stage") or "")
    fallback_applied = bool(audit.get("fallback_applied", False))
    metrics = result.get("metrics") or {}
    solver_name = str(audit.get("solver_name") or metrics.get("solver") or "")
    if failure_stage == "solver_execution":
        message = f"求解器 {solver_name or 'unknown'} 执行失败，方案已阻断。"
    elif unplaced_count:
        message = f"没有货物被成功放置，共 {unplaced_count} 件货物保持未装，方案已阻断。"
    else:
        message = "方案生成失败，流程已阻断。"
    return {
        "status": status,
        "message": message,
        "errors": errors,
        "unplaced_count": unplaced_count,
        "failure_stage": failure_stage,
        "solver_name": solver_name,
        "fallback_applied": fallback_applied,
    }


def build_rule_confirmation(
    rule_catalog: List[Any],
    rule_enabled: Dict[str, bool] | None,
) -> Dict[str, Any]:
    """Summarize the currently enabled/disabled loading rules."""
    enabled_state = rule_enabled or {}
    enabled_rules: List[Dict[str, Any]] = []
    disabled_rules: List[Dict[str, Any]] = []

    for rule in rule_catalog:
        rule_id, name, rule_type, desc, priority = rule[:5]
        row = {
            "rule_id": rule_id,
            "name": name,
            "rule_type": rule_type,
            "description": desc,
            "priority": priority,
        }
        if enabled_state.get(rule_id, True):
            enabled_rules.append(row)
        else:
            disabled_rules.append(row)

    disabled_count = len(disabled_rules)
    if disabled_count:
        message = f"规则确认完成：启用 {len(enabled_rules)} 条，跳过 {disabled_count} 条。跳过规则需人工确认风险。"
    else:
        message = f"规则确认完成：{len(enabled_rules)} 条规则均已启用。"

    return {
        "enabled_count": len(enabled_rules),
        "disabled_count": disabled_count,
        "enabled_rules": enabled_rules,
        "disabled_rules": disabled_rules,
        "message": message,
    }


def decision_summary_markdown(
    data_summary: Dict[str, Any],
    rule_summary: Dict[str, Any],
) -> str:
    """Render data-check and rule-confirmation summaries as Markdown."""
    lines = [
        "### 数据体检报告",
        data_summary.get("message", ""),
        f"- 导入格式：{data_summary.get('format_detected', 'unknown')}",
        f"- 货物种类：{data_summary.get('cargo_count', 0)}",
        f"- 字段映射数：{data_summary.get('mapped_field_count', 0)}",
        f"- 提示/警告：{data_summary.get('warning_count', 0)} 条",
        "",
        "### 装载规则确认",
        rule_summary.get("message", ""),
        f"- 已启用规则：{rule_summary.get('enabled_count', 0)} 条",
        f"- 已跳过规则：{rule_summary.get('disabled_count', 0)} 条",
    ]
    disabled = rule_summary.get("disabled_rules", [])
    if disabled:
        lines.append("- 跳过规则清单：" + "、".join(rule["rule_id"] for rule in disabled))
    return "\n".join(lines)


def _contains_any(text: str, keywords: List[str]) -> bool:
    lower = text.lower()
    return any(keyword.lower() in lower for keyword in keywords)


def build_plan_logic_explanation(plan: Any) -> str:
    """Explain why the generated plan is arranged this way."""
    placed_items = list(getattr(plan, "placed_items", []) or [])
    placed_count = len(placed_items)
    unplaced_count = len(getattr(plan, "unplaced_items", []) or [])
    heavy_count = sum(
        1 for item in placed_items
        if float(getattr(item, "weight", 0) or 0) >= 200
        or _contains_any(str(getattr(item, "category", "")), ["heavy", "重"])
    )
    fragile_count = sum(
        1 for item in placed_items
        if _contains_any(str(getattr(item, "category", "")), ["fragile", "易碎"])
    )
    destinations = sorted({str(getattr(item, "destination", "")) for item in placed_items if getattr(item, "destination", "")})
    volume_rate = float(getattr(plan, "volume_utilization", 0) or 0)
    weight_rate = float(getattr(plan, "weight_utilization", 0) or 0)

    lines = [
        "本方案按“后送先装、由内到外、由下到上”的作业逻辑生成，先把后卸货物放到车厢内侧，方便到站卸货。",
        f"本车已装 {placed_count} 件，未装 {unplaced_count} 件；体积利用率 {volume_rate:.1f}%，重量利用率 {weight_rate:.1f}%。",
    ]
    if destinations:
        lines.append(f"目的地按 {len(destinations)} 组归集，便于现场按站点复核：{'、'.join(destinations[:5])}。")
    if heavy_count:
        lines.append(f"检测到 {heavy_count} 件重货，方案优先提示重货打底，降低重心和搬运风险。")
    if fragile_count:
        lines.append(f"检测到 {fragile_count} 件易碎货，方案提示避免上方压货，降低货损风险。")
    if unplaced_count:
        lines.append("存在未装货物，需要加车、换车、拆分运输或人工复核后再执行。")
    return "\n".join(lines)


def build_risk_advice(plan: Any) -> str:
    """Build fine-grained risk advice grouped for worker review."""
    placed_items = list(getattr(plan, "placed_items", []) or [])
    unplaced_items = list(getattr(plan, "unplaced_items", []) or [])
    risks = list(getattr(plan, "risks", []) or [])

    heavy_items = [
        item for item in placed_items
        if float(getattr(item, "weight", 0) or 0) >= 200
        or _contains_any(str(getattr(item, "category", "")), ["heavy", "重"])
    ]
    fragile_items = [
        item for item in placed_items
        if _contains_any(str(getattr(item, "category", "")), ["fragile", "易碎"])
    ]
    liquid_items = [
        item for item in placed_items
        if _contains_any(str(getattr(item, "category", "")), ["liquid", "液"])
    ]
    high_cg_risks = [
        risk for risk in risks
        if _contains_any(str(getattr(risk, "code", "")) + " " + str(getattr(risk, "message", "")), ["cg", "重心", "imbalance", "不均"])
    ]

    loading = "装卸风险："
    if heavy_items:
        loading += f"有 {len(heavy_items)} 件重货，建议优先安排两人或机械辅助搬运，装后复核底层稳定性。"
    else:
        loading += "未发现明显超重单件，按正常人工搬运节奏执行。"

    transport = "运输风险："
    if high_cg_risks:
        transport += f"发现 {len(high_cg_risks)} 条重心或平衡提示，发车前复核左右重量和绑扎固定。"
    else:
        transport += "未发现明确重心风险，仍需完成整车绑扎和车门关闭复核。"

    damage_parts = []
    if fragile_items:
        damage_parts.append(f"{len(fragile_items)} 件易碎货需避压")
    if liquid_items:
        damage_parts.append(f"{len(liquid_items)} 件液体货需直立")
    damage = "货损风险：" + ("；".join(damage_parts) + "。" if damage_parts else "未发现明显易碎/液体货物风险，按普通货物固定要求执行。")

    dispatch = "调度风险："
    if unplaced_items:
        ids = "、".join(str(getattr(item, "id", "")) for item in unplaced_items[:5])
        dispatch += f"仍有 {len(unplaced_items)} 件未装货物（{ids}），需要补车、换车或拆分运输。"
    else:
        dispatch += "未装货物为 0 件，当前方案可进入现场复核。"

    return "\n".join([loading, transport, damage, dispatch])


def _classify_unplaced_reason(reason_text: str) -> tuple[str, str]:
    text = (reason_text or "").lower()
    if any(token in text for token in ["oversize", "超尺寸", "exceed", "length", "width", "height"]):
        return "超尺寸", "核对货物实际尺寸；如尺寸无误，换用更大车型或拆分货物。"
    if any(token in text for token in ["overweight", "超重", "weight"]):
        return "超重", "核对货物重量；如重量无误，减少同车货物或换用更大载重车辆。"
    if any(token in text for token in ["rule", "conflict", "fragile", "stack", "规则", "易碎", "堆叠"]):
        return "规则冲突", "保留安全规则，调整货物顺序或拆分运输，不建议现场强行装入。"
    if any(token in text for token in ["capacity", "space", "insufficient", "容量", "空间"]):
        return "容量不足", "增加车辆、换用更大车型，或将该货物转入下一车次。"
    return "待复核", "请现场复核尺寸、重量、包装状态和车辆可用空间后再决定处理方式。"


def build_unplaced_summary(plan: Any) -> Dict[str, Any]:
    """Build a structured unplaced-cargo summary that is always visible."""
    unplaced_items = list(getattr(plan, "unplaced_items", []) or [])
    rows: List[Dict[str, Any]] = []
    for item in unplaced_items:
        raw_reason = str(getattr(item, "unplaced_reason", "") or getattr(item, "remark", "") or "")
        reason, advice = _classify_unplaced_reason(raw_reason)
        rows.append(
            {
                "cargo_id": getattr(item, "id", getattr(item, "cargo_id", "")),
                "cargo_name": getattr(item, "name", getattr(item, "cargo_name", "")),
                "destination": getattr(item, "destination", ""),
                "quantity": getattr(item, "quantity", 1),
                "reason": reason,
                "raw_reason": raw_reason,
                "advice": advice,
            }
        )

    count = len(unplaced_items)
    message = (
        "未装货物为 0 件，当前方案在装载完整性上可进入现场复核。"
        if count == 0
        else f"未装货物共 {count} 件，需要在发车前确认补车、换车、拆分或延后运输。"
    )
    return {"count": count, "rows": rows, "message": message}


def build_site_checklist(plan: Any) -> List[Dict[str, Any]]:
    """Build a worker-facing checklist for low-staff loading operations."""
    placed_count = len(list(getattr(plan, "placed_items", []) or []))
    unplaced_count = len(list(getattr(plan, "unplaced_items", []) or []))
    vehicle = getattr(plan, "vehicle", None)
    vehicle_id = getattr(vehicle, "id", "")
    return [
        {
            "stage": "装车前",
            "check_item": "核对车辆与货物",
            "standard": f"确认车辆 {vehicle_id}、待装件数、目的地和特殊标签与系统方案一致。",
        },
        {
            "stage": "装车前",
            "check_item": "确认特殊货物",
            "standard": "重货、易碎品、液体货、异形货先贴明显标识，装车人员开始前口头确认一次。",
        },
        {
            "stage": "分层复核",
            "check_item": "每层完成后核对件数",
            "standard": f"按作业顺序表逐件勾选，当前车计划已装 {placed_count} 件。",
        },
        {
            "stage": "分层复核",
            "check_item": "复核禁压和支撑",
            "standard": "易碎品上方不压重货，非底层货物下方有稳定支撑。",
        },
        {
            "stage": "整体验收",
            "check_item": "复核未装货物",
            "standard": f"未装货物 {unplaced_count} 件；若不为 0，必须确认补车、换车或延后运输。",
        },
        {
            "stage": "整体验收",
            "check_item": "绑扎与车门检查",
            "standard": "完成整车绑扎，确认货物无明显晃动，车门可正常关闭。",
        },
        {
            "stage": "现场异常",
            "check_item": "尺寸或车辆不符",
            "standard": "暂停装车，记录异常，不手工覆盖坐标，重新配载或人工复核后再继续。",
        },
        {
            "stage": "现场异常",
            "check_item": "包装破损或变形",
            "standard": "拍照记录并标记人工复核，必要时移出本车方案。",
        },
    ]


def _dims_close(left: Any, right: Any) -> bool:
    try:
        return abs(float(left) - float(right)) < 0.01
    except (TypeError, ValueError):
        return False


def describe_orientation(
    placed_dims: tuple[Any, Any, Any],
    original_dims: tuple[Any, Any, Any] | None = None,
) -> str:
    """Describe the chosen cuboid orientation for workers."""
    if not original_dims:
        return "按表中长宽高摆放"

    l, w, h = placed_dims
    original_l, original_w, original_h = original_dims
    if _dims_close(l, original_l) and _dims_close(w, original_w) and _dims_close(h, original_h):
        return "顺车厢方向放：原长沿车长，标识面朝上"
    if _dims_close(l, original_w) and _dims_close(w, original_l) and _dims_close(h, original_h):
        return "横向放：原长沿车宽，水平旋转90度"
    if not _dims_close(h, original_h):
        return "侧放/躺放：高度方向已改变，装前确认允许旋转"
    return "已旋转摆放：按本行长宽高定位"


def build_operation_sequence(
    plan: Any,
    original_dims: Dict[str, tuple[Any, Any, Any]] | None = None,
) -> List[Dict[str, Any]]:
    """Build a step-by-step loading sequence from placed cargo.

    Rule: load from inside to outside first, and within the same depth load
    lower cargo before upper cargo. The current coordinate convention assumes
    larger x means deeper inside the vehicle.
    """
    placed_items = list(getattr(plan, "placed_items", []) or [])
    if not placed_items:
        return []

    z_levels = sorted({float(getattr(item, "z", 0) or 0) for item in placed_items})
    z_to_layer = {z: index + 1 for index, z in enumerate(z_levels)}

    sorted_items = sorted(
        placed_items,
        key=lambda item: (
            -float(getattr(item, "x", 0) or 0),
            float(getattr(item, "z", 0) or 0),
            -int(getattr(item, "destination_seq", 0) or 0),
            float(getattr(item, "y", 0) or 0),
            int(getattr(item, "sequence_order", 0) or 0),
        ),
    )

    rows: List[Dict[str, Any]] = []
    vehicle = getattr(plan, "vehicle", None)
    vehicle_id = getattr(vehicle, "id", "")
    dims_by_id = original_dims or {}
    for step_no, item in enumerate(sorted_items, 1):
        z = float(getattr(item, "z", 0) or 0)
        layer_no = z_to_layer[z]
        cargo_id = getattr(item, "cargo_id", "")
        orientation_note = describe_orientation(
            (
                getattr(item, "length", 0),
                getattr(item, "width", 0),
                getattr(item, "height", 0),
            ),
            dims_by_id.get(cargo_id),
        )
        rows.append(
            {
                "step_no": step_no,
                "vehicle_id": vehicle_id,
                "cargo_id": cargo_id,
                "cargo_name": getattr(item, "cargo_name", ""),
                "layer_no": layer_no,
                "x": getattr(item, "x", 0),
                "y": getattr(item, "y", 0),
                "z": getattr(item, "z", 0),
                "length": getattr(item, "length", 0),
                "width": getattr(item, "width", 0),
                "height": getattr(item, "height", 0),
                "weight": getattr(item, "weight", 0),
                "destination": getattr(item, "destination", ""),
                "category": getattr(item, "category", ""),
                "orientation_note": orientation_note,
                "operation_note": (
                    f"第 {step_no} 步：装 {getattr(item, 'cargo_name', '') or cargo_id}，"
                    f"放在第 {layer_no} 层；按由内到外、由下到上的顺序装车。"
                ),
            }
        )

    return rows


def operation_sequence_to_csv(rows: List[Dict[str, Any]]) -> bytes:
    """Serialize operation sequence rows as UTF-8-SIG CSV bytes."""
    fieldnames = [
        "step_no",
        "vehicle_id",
        "cargo_id",
        "cargo_name",
        "layer_no",
        "x",
        "y",
        "z",
        "length",
        "width",
        "height",
        "weight",
        "destination",
        "category",
        "orientation_note",
        "operation_note",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue().encode("utf-8-sig")
