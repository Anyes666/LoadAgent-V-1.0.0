"""Stable, deterministic operational output built from Planner results.

This module does not choose vehicles, calculate coordinates, evaluate rules, or
change Commercial Score. It only normalizes already-produced decisions for
audit and field execution.
"""

from __future__ import annotations

import csv
import html
import io
import json
from pathlib import Path
from typing import Any

import pandas as pd

from src.loadagent.application.diagnostics.bottleneck_taxonomy import REASON_CATEGORIES
from src.loadagent.domain.packing.scoring import score_candidate

RECOMMENDATIONS = {
    "vehicle_dimension_impossible": (
        "use_larger_vehicle",
        "核对货物尺寸；尺寸无误时换用更长、更宽或更高车型。",
        "change_vehicle_or_split",
    ),
    "vehicle_weight_limit": (
        "increase_payload_or_split",
        "核对单件重量；重量无误时换用更高载重车辆或拆单。",
        "change_vehicle_or_split",
    ),
    "vehicle_capacity_exhausted": (
        "add_vehicle_or_split",
        "当前车辆容量已耗尽，建议增加车辆或拆分车次。",
        "add_vehicle_or_split",
    ),
    "floor_only_constraint": (
        "reserve_floor_space",
        "保留重货落地约束，预留底层空间或拆分车次。",
        "adjust_order_or_split",
    ),
    "protected_top_constraint": (
        "preserve_protected_top",
        "保留禁压保护，调整顺序、包装承压属性需人工确认，或拆分车次。",
        "adjust_order_or_manual_review",
    ),
    "composite_support_missing": (
        "manual_composite_support_review",
        "当前 Solver 未生成跨顶部空间方案，建议人工复核或使用备用方案。",
        "manual_review",
    ),
    "ordering_fit_loss": (
        "review_fit_loss_sequence",
        "关键连续空间被前序货物占用；复核顺序，但不假定简单重排必然解决。",
        "review_ordering",
    ),
    "no_single_space_fit": (
        "retry_candidate_search",
        "当前候选搜索未找到单块可行空间；该结果不证明物理不可行，应先重试或重排。",
        "retry_planner",
    ),
    "regular_lane_pattern_search_not_proven": (
        "retry_bounded_solver",
        "当前时限内已返回安全可行方案，但尚未证明最优；增加求解预算或复核运力后重试。",
        "retry_planner",
    ),
    "regular_lane_pattern_lane_length_shortfall": (
        "add_verified_lane_capacity",
        "安全层型的最小总车道长度超过当前车队可用长度；增加经3D复核可行的车辆或拆分车次。",
        "change_vehicle_or_split",
    ),
    "regular_lane_pattern_capacity_and_search_gap": (
        "add_lane_capacity_then_retry",
        "当前车队存在已证明的安全层型长度缺口，同时限时搜索尚未证明最优；应先补充经核实的运力，再重新执行3D求解。",
        "change_vehicle_then_retry",
    ),
    "candidate_exhausted_collision": (
        "review_collision_candidates",
        "候选位置均发生碰撞，建议人工复核货物尺寸和当前布局。",
        "manual_review",
    ),
    "candidate_exhausted_support": (
        "review_support_candidates",
        "候选位置均未满足支撑要求，建议人工复核支撑条件。",
        "manual_review",
    ),
    "unknown": (
        "manual_review_required",
        "原因尚不能稳定分类，必须人工复核，不生成确定性处置结论。",
        "manual_review",
    ),
    "input_validation_failed": (
        "correct_input_contract",
        "修正输入字段、标识或数值后重新运行；阻断结果不得进入现场执行。",
        "correct_input",
    ),
}


def _records(value: Any) -> list[dict]:
    if isinstance(value, pd.DataFrame):
        return value.where(pd.notna(value), None).to_dict("records")
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, dict)]
    return []


def _json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, pd.DataFrame):
        return _records(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, set):
        return [_json_safe(item) for item in sorted(value, key=str)]
    if hasattr(value, "tolist") and not isinstance(value, (str, bytes, list, tuple, dict)):
        try:
            return _json_safe(value.tolist())
        except (TypeError, ValueError):
            pass
    if hasattr(value, "item"):
        try:
            return _json_safe(value.item())
        except (TypeError, ValueError):
            pass
    if not isinstance(value, (str, bytes)):
        try:
            missing = pd.isna(value)
            if isinstance(missing, bool) and missing:
                return None
        except (TypeError, ValueError):
            pass
    return value


def _objective_reason(cargo: dict, vehicles: list[dict]) -> tuple[str | None, dict]:
    length = cargo.get("length_cm", 0)
    width = cargo.get("width_cm", 0)
    height = cargo.get("height_cm", 0)
    can_rotate = str(cargo.get("can_rotate", "yes")).strip().lower() in {"yes", "true", "1"}
    orientations = [(length, width, height)]
    if can_rotate:
        orientations = list(
            dict.fromkeys(
                [
                    (length, width, height),
                    (width, length, height),
                    (length, height, width),
                    (height, length, width),
                    (width, height, length),
                    (height, width, length),
                ]
            )
        )
    fits_dimension = any(
        float(dx) <= float(vehicle.get("inner_length_cm", 0))
        and float(dy) <= float(vehicle.get("inner_width_cm", 0))
        and float(dz) <= float(vehicle.get("inner_height_cm", 0))
        for vehicle in vehicles
        for dx, dy, dz in orientations
    )
    if not fits_dimension:
        gap_options = []
        for vehicle in vehicles:
            for dx, dy, dz in orientations:
                gaps = {
                    "length_cm": max(0.0, float(dx) - float(vehicle.get("inner_length_cm", 0))),
                    "width_cm": max(0.0, float(dy) - float(vehicle.get("inner_width_cm", 0))),
                    "height_cm": max(0.0, float(dz) - float(vehicle.get("inner_height_cm", 0))),
                }
                gap_options.append((sum(gaps.values()), str(vehicle.get("vehicle_id", "")), gaps))
        _, closest_vehicle_id, dimension_gap = min(gap_options, default=(0.0, "", {}))
        max_dims = {
            "max_inner_length_cm": max(
                (float(v.get("inner_length_cm", 0)) for v in vehicles), default=0.0
            ),
            "max_inner_width_cm": max(
                (float(v.get("inner_width_cm", 0)) for v in vehicles), default=0.0
            ),
            "max_inner_height_cm": max(
                (float(v.get("inner_height_cm", 0)) for v in vehicles), default=0.0
            ),
        }
        return "vehicle_dimension_impossible", {
            "cargo_dimensions_cm": [float(value) for value in orientations[0]],
            "closest_vehicle_id": closest_vehicle_id,
            "dimension_gap_cm": dimension_gap,
            **max_dims,
        }
    if vehicles and all(
        float(cargo.get("weight_kg", 0)) > float(v.get("max_weight_kg", 0)) for v in vehicles
    ):
        max_weight = max(float(v.get("max_weight_kg", 0)) for v in vehicles)
        cargo_weight = float(cargo.get("weight_kg", 0))
        return "vehicle_weight_limit", {
            "cargo_weight_kg": cargo_weight,
            "max_vehicle_weight_kg": max_weight,
            "weight_gap_kg": cargo_weight - max_weight,
        }
    return None, {}


def build_recommendation(primary: str, cargo_id: str, evidence: dict | None = None) -> dict:
    """Return the stable action contract for one already-diagnosed reason."""
    code, message, action = RECOMMENDATIONS.get(primary, RECOMMENDATIONS["unknown"])
    return {
        "recommendation_code": code,
        "message": message,
        "evidence": _json_safe(evidence or {}),
        "suggested_action": action,
        "affected_cargo_ids": [cargo_id],
    }


def _diagnosis_for(
    cargo_id: str,
    cargo_by_id: dict[str, dict],
    vehicles: list[dict],
    diagnoses: dict[str, dict],
    unplaced: dict,
) -> dict:
    supplied = dict(diagnoses.get(cargo_id) or {})
    primary = supplied.get("primary_reason")
    reason_source = str(supplied.get("reason_source") or "unknown")
    reason_confidence = str(supplied.get("reason_confidence") or "unknown")
    objective_evidence = {}
    if not primary:
        primary, objective_evidence = _objective_reason(cargo_by_id.get(cargo_id, {}), vehicles)
        if primary:
            reason_source = "capacity_precheck"
            reason_confidence = "derived"
    if not primary:
        code = str(
            unplaced.get("primary_reason_code")
            or unplaced.get("reason_code")
            or unplaced.get("unplaced_reason")
            or ""
        )
        primary = (
            code if code in REASON_CATEGORIES or code == "input_validation_failed" else "unknown"
        )
        reason_source = str(unplaced.get("reason_source") or "unknown")
        reason_confidence = str(unplaced.get("reason_confidence") or "unknown")
    if reason_source not in {
        "solver_trace",
        "post_check",
        "capacity_precheck",
        "rule_engine",
        "unknown",
    }:
        reason_source = "unknown"
    if reason_confidence not in {"confirmed", "derived", "unknown"}:
        reason_confidence = "unknown"
    evidence = dict(supplied.get("evidence") or {})
    evidence.update(objective_evidence)
    return {
        "cargo_id": cargo_id,
        "primary_reason": primary,
        "secondary_reasons": list(
            supplied.get("secondary_reasons") or unplaced.get("secondary_reason_codes") or []
        ),
        "reason_source": reason_source,
        "reason_confidence": reason_confidence,
        "category": "input_contract_invalid"
        if primary == "input_validation_failed"
        else REASON_CATEGORIES.get(primary, "unknown"),
        "first_fit_loss_step": supplied.get("first_fit_loss_step"),
        "first_fit_loss_caused_by": supplied.get("first_fit_loss_caused_by"),
        "evidence": _json_safe(evidence),
        "recommendation": build_recommendation(primary, cargo_id, evidence),
    }


def _fallback_applied(audit: Any) -> bool:
    if isinstance(audit, dict):
        selected = bool(audit.get("fallback_applied") or audit.get("r006_fallback_selected"))
        return selected or any(_fallback_applied(value) for value in audit.values())
    if isinstance(audit, list):
        return any(_fallback_applied(value) for value in audit)
    return False


def _normalize_candidate_audit(audit: Any) -> dict:
    """将求解器的列表型候选审计收敛为 Decision 的字典合同。"""
    safe_audit = _json_safe(audit or {})
    if isinstance(safe_audit, list):
        return {"vehicle_combination_audit": safe_audit}
    return safe_audit


def build_operational_decision(
    planning_result: dict,
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    *,
    diagnoses: dict[str, dict] | None = None,
) -> dict:
    """Build the stable operational decision contract from a real Planner run."""
    result = planning_result or {}
    cargo_records = _records(cargo_df)
    vehicle_records = _records(vehicle_df)
    cargo_by_id = {str(row.get("cargo_id")): row for row in cargo_records}
    placements = _records(result.get("result_df"))
    unplaced = _records(result.get("unplaced_df"))
    diagnosis_map = diagnoses or {}
    diagnosis_rows = [
        _diagnosis_for(
            str(row.get("cargo_id", "")), cargo_by_id, vehicle_records, diagnosis_map, row
        )
        for row in unplaced
    ]
    selected_vehicle_ids = sorted(
        {str(row.get("vehicle_id")) for row in placements if row.get("vehicle_id")}
    )
    operation_sequence = []
    for step, row in enumerate(
        sorted(
            placements,
            key=lambda item: (
                str(item.get("vehicle_id", "")),
                int(item.get("load_seq", 0)),
                str(item.get("cargo_id", "")),
            ),
        ),
        1,
    ):
        cargo = cargo_by_id.get(str(row.get("cargo_id")), {})
        operation_sequence.append(
            {
                "step_no": step,
                "vehicle_id": row.get("vehicle_id"),
                "cargo_id": row.get("cargo_id"),
                "cargo_name": cargo.get("cargo_name", cargo.get("name", "")),
                "load_seq": row.get("load_seq"),
                "unload_seq": cargo.get("unload_seq"),
                "x": row.get("x"),
                "y": row.get("y"),
                "z": row.get("z"),
                "orientation": row.get("orientation"),
                "dim_x": row.get("dim_x"),
                "dim_y": row.get("dim_y"),
                "dim_z": row.get("dim_z"),
            }
        )
    post_check = _json_safe(result.get("post_check") or [])
    hard_fail_count = sum(1 for item in post_check if item.get("status") == "fail")
    metrics = _json_safe(result.get("metrics") or {})
    commercial = score_candidate(
        {
            "result": placements,
            "unplaced": unplaced,
            "post_check": post_check,
            "metrics": metrics,
        }
    )
    commercial_summary = {
        key: commercial[key]
        for key in (
            "executable",
            "complete",
            "completion_ratio",
            "placed_count",
            "unplaced_count",
            "risk_count",
        )
    }
    commercial_summary.update(
        {
            "volume_utilization": float(metrics.get("volume_utilization", 0) or 0),
            "weight_utilization": float(metrics.get("weight_utilization", 0) or 0),
            "vehicle_count": int(metrics.get("vehicle_count", len(selected_vehicle_ids)) or 0),
            "vehicle_cost": float(metrics["vehicle_cost"])
            if metrics.get("vehicle_cost") is not None
            else None,
        }
    )
    recommendation_counts: dict[str, int] = {}
    for row in diagnosis_rows:
        code = row["recommendation"]["recommendation_code"]
        recommendation_counts[code] = recommendation_counts.get(code, 0) + 1
    candidate_audit = _normalize_candidate_audit(result.get("candidate_audit"))
    return {
        "contract_version": "phase2.5-v1",
        "status": str(result.get("status") or "blocked"),
        "errors": [str(item) for item in (result.get("errors") or [])],
        "warnings": [str(item) for item in (result.get("warnings") or [])],
        "cargo_count": len(cargo_records),
        "placed_count": len(placements),
        "unplaced_count": len(unplaced),
        "selected_vehicle_ids": selected_vehicle_ids,
        "selected_vehicles": [
            row for row in vehicle_records if str(row.get("vehicle_id")) in selected_vehicle_ids
        ],
        "placements": _json_safe(placements),
        "unplaced": _json_safe(unplaced),
        "diagnoses": diagnosis_rows,
        "unknown_count": sum(row["primary_reason"] == "unknown" for row in diagnosis_rows),
        "recommendation_summary": {
            "count": len(diagnosis_rows),
            "recommendation_code_counts": dict(sorted(recommendation_counts.items())),
        },
        "post_check": post_check,
        "hard_fail_count": hard_fail_count,
        "metrics": metrics,
        "commercial_score_summary": commercial_summary,
        "candidate_audit": candidate_audit,
        "fallback_applied": _fallback_applied(candidate_audit),
        "elapsed": float(result.get("elapsed", 0) or 0),
        "operation_sequence": operation_sequence,
    }


def decision_to_json_bytes(decision: dict) -> bytes:
    return json.dumps(_json_safe(decision), ensure_ascii=False, sort_keys=True, indent=2).encode(
        "utf-8"
    )


def operation_sequence_to_csv_bytes(decision: dict) -> bytes:
    rows = list(decision.get("operation_sequence") or [])
    fields = [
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
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    writer.writerows({field: row.get(field) for field in fields} for row in rows)
    return buffer.getvalue().encode("utf-8-sig")


def decision_to_html(decision: dict) -> str:
    diagnoses = "".join(
        "<tr>"
        + "".join(
            f"<td>{html.escape(str(row.get(key, '')))}</td>"
            for key in ("cargo_id", "primary_reason", "category")
        )
        + f"<td>{html.escape(str(row.get('recommendation', {}).get('message', '')))}</td>"
        + "</tr>"
        for row in decision.get("diagnoses", [])
    )
    explanation = (
        decision.get("explanation") if isinstance(decision.get("explanation"), dict) else None
    )
    explanation_html = ""
    if explanation:
        claim_items = "".join(
            f'<li data-claim-code="{html.escape(str(claim.get("claim_code", "")))}">'
            f"{html.escape(str(claim.get('message', '')))}</li>"
            for claim in explanation.get("claims", [])
        )
        validation_items = "".join(
            f"<li>{html.escape(str(item))}</li>"
            for item in explanation.get("validation_errors", [])
        )
        explanation_html = (
            '<section id="grounded-explanation"><h2>决策解释</h2>'
            f"<p>{html.escape(str(explanation.get('summary', '')))}</p>"
            f"<p>受众：{html.escape(str(explanation.get('audience', '')))}；"
            f"解释降级：{'是' if explanation.get('explanation_fallback_applied') else '否'}</p>"
            f"<ul>{claim_items}</ul>"
            f"<h3>解释校验记录</h3><ul>{validation_items}</ul></section>"
        )
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>LoadAgent 决策结果</title>'
        "<body><h1>LoadAgent 决策结果</h1>"
        f"<p>状态：{html.escape(str(decision.get('status', 'blocked')))}</p>"
        f"<p>已装：{int(decision.get('placed_count', 0))}；未装：{int(decision.get('unplaced_count', 0))}</p>"
        f"<p>回退：{'是' if decision.get('fallback_applied') else '否'}</p>"
        f"<p>错误：{html.escape('；'.join(str(item) for item in decision.get('errors', [])))}</p>"
        f"<p>警告：{html.escape('；'.join(str(item) for item in decision.get('warnings', [])))}</p>"
        "<h2>未装诊断与建议</h2><table><thead><tr><th>货物</th><th>主因</th><th>类别</th><th>建议</th></tr></thead>"
        f"<tbody>{diagnoses}</tbody></table>{explanation_html}</body></html>"
    )


def export_operational_decision(decision: dict, output_dir: str | Path) -> dict[str, str]:
    """Write the three public Phase 2.5 artifacts and return their paths."""
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": target / "decision_result.json",
        "html": target / "decision_result.html",
        "csv": target / "operation_sequence.csv",
    }
    paths["json"].write_bytes(decision_to_json_bytes(decision))
    paths["html"].write_text(decision_to_html(decision), encoding="utf-8")
    paths["csv"].write_bytes(operation_sequence_to_csv_bytes(decision))
    return {name: str(path) for name, path in paths.items()}
