"""Deterministic claims, immutable fact bindings, and Evidence Packs."""

from __future__ import annotations

from typing import Any

from src.loadagent.integrations.llm.explanation_context import ExplanationContext


EXPLANATION_VERSION = "phase3-v2"
SUPPORTED_AUDIENCES = {"dispatcher", "manager", "driver", "operation", "reviewer"}


class _BindingBuilder:
    def __init__(self, context: ExplanationContext):
        self.context = context
        self.bindings: dict[str, dict] = {}

    def add(
        self,
        binding_id: str,
        source_path: str,
        semantic_role: str,
        entity_type: str,
        entity_id: str,
        value_type: str,
        unit: str | None = None,
    ) -> str:
        if binding_id not in self.bindings:
            self.bindings[binding_id] = {
                "binding_id": binding_id,
                "source_path": source_path,
                "semantic_role": semantic_role,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "value_type": value_type,
                "value": self.context.resolve(source_path),
                "unit": unit,
            }
        return binding_id


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _fact(binding_id: str) -> dict:
    return {"type": "fact", "binding_id": binding_id}


def _claim(
    claim_id: str,
    claim_code: str,
    severity: str,
    affected_ids: list[str],
    evidence_refs: list[str],
    segments: list[dict],
    suggested_action: str = "",
) -> dict:
    return {
        "claim_id": claim_id,
        "claim_code": claim_code,
        "severity": severity,
        "affected_ids": affected_ids,
        "evidence_refs": evidence_refs,
        "binding_ids": [part["binding_id"] for part in segments if part["type"] == "fact"],
        "segments": segments,
        "suggested_action": suggested_action,
    }


def _status_claim(context: ExplanationContext, bindings: _BindingBuilder) -> dict:
    data = context.data
    status = bindings.add(
        "decision.status", "context.status", "status", "decision", "decision", "string"
    )
    placed = bindings.add(
        "decision.placed_count",
        "context.placed_count",
        "placed_count",
        "decision",
        "decision",
        "integer",
        "件",
    )
    unplaced = bindings.add(
        "decision.unplaced_count",
        "context.unplaced_count",
        "unplaced_count",
        "decision",
        "decision",
        "integer",
        "件",
    )
    labels = {
        "ok": "方案正常完成，",
        "needs_review": "方案已生成但需复核，",
        "partial": "方案仅完成部分装载，",
        "blocked": "方案已阻断，不能进入现场执行，",
    }
    return _claim(
        "decision-status",
        "decision_status",
        "error"
        if data["status"] == "blocked"
        else "warning"
        if data["status"] in {"partial", "needs_review"}
        else "info",
        [],
        ["context.status", "context.placed_count", "context.unplaced_count"],
        [
            _text(labels[data["status"]] + "状态为 "),
            _fact(status),
            _text("；已装 "),
            _fact(placed),
            _text(" 件，未装 "),
            _fact(unplaced),
            _text(" 件。"),
        ],
        "manual_review" if data["status"] == "blocked" else "",
    )


def _diagnosis_segments(index: int, diagnosis: dict, bindings: _BindingBuilder) -> list[dict]:
    cargo_id = str(diagnosis["cargo_id"])
    cargo = bindings.add(
        f"diagnosis.{index}.cargo_id",
        f"context.diagnoses.{index}.cargo_id",
        "cargo_id",
        "cargo",
        cargo_id,
        "string",
    )
    reason = bindings.add(
        f"diagnosis.{index}.primary_reason",
        f"context.diagnoses.{index}.primary_reason",
        "primary_reason",
        "cargo",
        cargo_id,
        "string",
    )
    evidence = diagnosis.get("evidence") or {}
    if diagnosis["primary_reason"] == "vehicle_dimension_impossible":
        vehicle = bindings.add(
            f"diagnosis.{index}.closest_vehicle",
            f"context.diagnoses.{index}.evidence.closest_vehicle_id",
            "vehicle_id",
            "vehicle",
            str(evidence.get("closest_vehicle_id", "")),
            "string",
        )
        length_gap = bindings.add(
            f"diagnosis.{index}.dimension_gap.length",
            f"context.diagnoses.{index}.evidence.dimension_gap_cm.length_cm",
            "dimension_gap_length",
            "cargo",
            cargo_id,
            "number",
            "cm",
        )
        return [
            _text("货物 "),
            _fact(cargo),
            _text(" 的原因是 "),
            _fact(reason),
            _text("；最接近车辆 "),
            _fact(vehicle),
            _text(" 的长度缺口为 "),
            _fact(length_gap),
            _text(" cm。"),
        ]
    if diagnosis["primary_reason"] == "vehicle_weight_limit":
        if "weight_gap_kg" in evidence:
            gap = bindings.add(
                f"diagnosis.{index}.weight_gap",
                f"context.diagnoses.{index}.evidence.weight_gap_kg",
                "weight_gap",
                "cargo",
                cargo_id,
                "number",
                "kg",
            )
            return [
                _text("货物 "),
                _fact(cargo),
                _text(" 的原因是 "),
                _fact(reason),
                _text("；重量缺口为 "),
                _fact(gap),
                _text(" kg。"),
            ]
        return [
            _text("货物 "),
            _fact(cargo),
            _text(" 的原因是 "),
            _fact(reason),
            _text("；当前证据未提供可核验的重量缺口，需复核原始求解记录。"),
        ]
    if diagnosis["primary_reason"] == "ordering_fit_loss":
        step = bindings.add(
            f"diagnosis.{index}.fit_loss_step",
            f"context.diagnoses.{index}.first_fit_loss_step",
            "fit_loss_step",
            "cargo",
            cargo_id,
            "integer",
            "步",
        )
        cause = bindings.add(
            f"diagnosis.{index}.fit_loss_cause",
            f"context.diagnoses.{index}.first_fit_loss_caused_by",
            "fit_loss_caused_by",
            "cargo",
            cargo_id,
            "string",
        )
        return [
            _text("货物 "),
            _fact(cargo),
            _text(" 的原因是 "),
            _fact(reason),
            _text("；在第 "),
            _fact(step),
            _text(" 次成功放置后首次失去可放性，责任货物为 "),
            _fact(cause),
            _text("；该时间线不构成重排收益证据。"),
        ]
    boundary = {
        "floor_only_constraint": "；必须保留落地规则，不建议绕过。",
        "protected_top_constraint": "；受保护顶面不能继续承载。",
        "no_single_space_fit": "；连续空间不足，剩余总体积不能证明可装。",
        "composite_support_missing": "；当前空间表示未生成跨顶部空间候选，需人工复核。",
        "candidate_exhausted_collision": "；已枚举候选均因碰撞被拒绝。",
        "candidate_exhausted_support": "；已枚举候选均未满足支撑要求。",
        "input_validation_failed": "；输入未通过公共 Schema 校验，流程在 Solver 前阻断。",
        "unknown": "；只能人工复核。",
        "vehicle_capacity_exhausted": "；当前车辆容量已耗尽。",
        "regular_lane_pattern_search_not_proven": "；当前时限内已返回安全方案，但尚未证明最优。",
        "regular_lane_pattern_lane_length_shortfall": "；安全层型所需总车道长度超过当前车队可用长度。",
        "regular_lane_pattern_capacity_and_search_gap": "；当前车队存在已证明的长度缺口，且限时搜索尚未证明最优。",
    }[diagnosis["primary_reason"]]
    return [_text("货物 "), _fact(cargo), _text(" 的原因是 "), _fact(reason), _text(boundary)]


def build_evidence_pack(context: ExplanationContext, audience: str = "dispatcher") -> dict:
    """Create claims that reference immutable typed bindings only."""
    if audience not in SUPPORTED_AUDIENCES:
        raise ValueError(f"unsupported audience: {audience}")
    data = context.data
    bindings = _BindingBuilder(context)
    claims = [_status_claim(context, bindings)]

    commercial = data["commercial_score_summary"]
    volume = bindings.add(
        "commercial.volume_utilization",
        "context.commercial_score_summary.volume_utilization",
        "volume_utilization",
        "decision",
        "decision",
        "number",
        "%",
    )
    weight = bindings.add(
        "commercial.weight_utilization",
        "context.commercial_score_summary.weight_utilization",
        "weight_utilization",
        "decision",
        "decision",
        "number",
        "%",
    )
    vehicle_count = bindings.add(
        "commercial.vehicle_count",
        "context.commercial_score_summary.vehicle_count",
        "vehicle_count",
        "decision",
        "decision",
        "integer",
        "辆",
    )
    cost = bindings.add(
        "commercial.vehicle_cost",
        "context.commercial_score_summary.vehicle_cost",
        "cost",
        "decision",
        "decision",
        "number",
        "元",
    )
    commercial_segments = [
        _text("商业摘要：体积利用率 "),
        _fact(volume),
        _text("%，重量利用率 "),
        _fact(weight),
        _text("%，车辆数 "),
        _fact(vehicle_count),
    ]
    if commercial.get("vehicle_cost") is None:
        commercial_segments += [_text("，成本数据 "), _fact(cost), _text("。")]
    else:
        commercial_segments += [_text("，成本 "), _fact(cost), _text(" 元。")]
    claims.append(
        _claim(
            "commercial-summary",
            "commercial_summary",
            "info",
            list(data["selected_vehicle_ids"]),
            [
                "context.commercial_score_summary.volume_utilization",
                "context.commercial_score_summary.weight_utilization",
                "context.commercial_score_summary.vehicle_count",
                "context.commercial_score_summary.vehicle_cost",
            ],
            commercial_segments,
        )
    )

    if data["selected_vehicle_ids"]:
        vehicle_segments = [_text("当前选择车辆为 ")]
        for index, vehicle_id in enumerate(data["selected_vehicle_ids"]):
            if index:
                vehicle_segments.append(_text("、"))
            vehicle_segments.append(
                _fact(
                    bindings.add(
                        f"selected_vehicle.{index}",
                        f"context.selected_vehicle_ids.{index}",
                        "vehicle_id",
                        "vehicle",
                        str(vehicle_id),
                        "string",
                    )
                )
            )
        complete = bindings.add(
            "commercial.complete",
            "context.commercial_score_summary.complete",
            "complete",
            "decision",
            "decision",
            "boolean",
        )
        ratio = bindings.add(
            "commercial.completion_ratio",
            "context.commercial_score_summary.completion_ratio",
            "completion_ratio",
            "decision",
            "decision",
            "number",
            "%",
        )
        vehicle_segments += [
            _text("；完整方案标记为 "),
            _fact(complete),
            _text("，完成率为 "),
            _fact(ratio),
            _text("。"),
        ]
        claims.append(
            _claim(
                "vehicle-selected",
                "vehicle_selected",
                "info",
                list(data["selected_vehicle_ids"]),
                [
                    "context.selected_vehicle_ids",
                    "context.commercial_score_summary.complete",
                    "context.commercial_score_summary.completion_ratio",
                ],
                vehicle_segments,
            )
        )

    for index, candidate in enumerate(data["candidate_audit_summary"]):
        if candidate["selected"] or not candidate["vehicle_ids"]:
            continue
        candidate_segments = [_text("候选车辆 ")]
        for vehicle_index, vehicle_id in enumerate(candidate["vehicle_ids"]):
            if vehicle_index:
                candidate_segments.append(_text("、"))
            candidate_segments.append(
                _fact(
                    bindings.add(
                        f"candidate.{index}.vehicle.{vehicle_index}",
                        f"context.candidate_audit_summary.{index}.vehicle_ids.{vehicle_index}",
                        "candidate_vehicle_id",
                        "vehicle",
                        vehicle_id,
                        "string",
                    )
                )
            )
        placed = bindings.add(
            f"candidate.{index}.placed",
            f"context.candidate_audit_summary.{index}.placed",
            "candidate_placed_count",
            "candidate",
            str(index),
            "integer",
            "件",
        )
        unplaced = bindings.add(
            f"candidate.{index}.unplaced",
            f"context.candidate_audit_summary.{index}.unplaced",
            "candidate_unplaced_count",
            "candidate",
            str(index),
            "integer",
            "件",
        )
        candidate_segments += [
            _text(" 已装 "),
            _fact(placed),
            _text(" 件、未装 "),
            _fact(unplaced),
            _text(" 件，未被最终选择。"),
        ]
        claims.append(
            _claim(
                f"candidate-not-selected-{index}",
                "candidate_not_selected",
                "info",
                candidate["vehicle_ids"],
                [f"context.candidate_audit_summary.{index}", "context.selected_vehicle_ids"],
                candidate_segments,
            )
        )

    for index, diagnosis in enumerate(data["diagnoses"]):
        cargo_id = str(diagnosis["cargo_id"])
        claims.append(
            _claim(
                f"unplaced-reason-{cargo_id}",
                "unplaced_reason",
                "warning" if diagnosis["primary_reason"] != "unknown" else "error",
                [cargo_id],
                [
                    f"context.diagnoses.{index}.primary_reason",
                    f"context.diagnoses.{index}.evidence",
                    f"context.diagnoses.{index}.first_fit_loss_step",
                    f"context.diagnoses.{index}.first_fit_loss_caused_by",
                ],
                _diagnosis_segments(index, diagnosis, bindings),
            )
        )
        code = bindings.add(
            f"diagnosis.{index}.recommendation_code",
            f"context.diagnoses.{index}.recommendation.recommendation_code",
            "recommendation_code",
            "cargo",
            cargo_id,
            "string",
        )
        action = bindings.add(
            f"diagnosis.{index}.suggested_action",
            f"context.diagnoses.{index}.recommendation.suggested_action",
            "suggested_action",
            "cargo",
            cargo_id,
            "string",
        )
        message = bindings.add(
            f"diagnosis.{index}.recommendation_message",
            f"context.diagnoses.{index}.recommendation.message",
            "recommendation_message",
            "cargo",
            cargo_id,
            "string",
        )
        primary_reason = bindings.add(
            f"diagnosis.{index}.recommendation_reason",
            f"context.diagnoses.{index}.primary_reason",
            "primary_reason",
            "cargo",
            cargo_id,
            "string",
        )
        claims.append(
            _claim(
                f"recommendation-{cargo_id}",
                "recommendation",
                "action",
                [cargo_id],
                [
                    f"context.diagnoses.{index}.primary_reason",
                    f"context.diagnoses.{index}.recommendation",
                ],
                [
                    _text("对应主因 "),
                    _fact(primary_reason),
                    _text("；建议代码 "),
                    _fact(code),
                    _text("；建议动作 "),
                    _fact(action),
                    _text("；建议内容："),
                    _fact(message),
                    _text("。"),
                ],
                str(diagnosis["recommendation"]["suggested_action"]),
            )
        )

    hard_fail = bindings.add(
        "decision.hard_fail_count",
        "context.hard_fail_count",
        "hard_fail_count",
        "decision",
        "decision",
        "integer",
        "条",
    )
    claims.append(
        _claim(
            "hard-fail-status",
            "hard_fail_status",
            "error" if data["hard_fail_count"] else "info",
            [],
            ["context.hard_fail_count", "context.post_check"],
            [_text("规则后检 hard fail 数量为 "), _fact(hard_fail), _text("。")],
            "stop_execution" if data["hard_fail_count"] else "",
        )
    )
    fallback = bindings.add(
        "decision.solver_fallback",
        "context.solver_fallback_applied",
        "solver_fallback",
        "decision",
        "decision",
        "boolean",
    )
    claims.append(
        _claim(
            "solver-fallback-status",
            "solver_fallback_status",
            "warning" if data["solver_fallback_applied"] else "info",
            [],
            ["context.solver_fallback_applied"],
            [_text("Solver fallback_applied 为 "), _fact(fallback), _text("。")],
        )
    )

    if data["errors"] or data["warnings"]:
        errors_count = bindings.add(
            "decision.error_count",
            "context.errors",
            "error_count",
            "decision",
            "decision",
            "list_length",
        )
        warnings_count = bindings.add(
            "decision.warning_count",
            "context.warnings",
            "warning_count",
            "decision",
            "decision",
            "list_length",
        )
        claims.append(
            _claim(
                "decision-messages",
                "decision_messages",
                "warning",
                [],
                ["context.errors", "context.warnings"],
                [
                    _text("决策包含 "),
                    _fact(errors_count),
                    _text(" 条错误和 "),
                    _fact(warnings_count),
                    _text(" 条警告，需按原始清单复核。"),
                ],
                "manual_review",
            )
        )

    for index, step in enumerate(data["operation_sequence"]):
        cargo_id = str(step["cargo_id"])
        vehicle_id = str(step["vehicle_id"])
        prefix = f"operation.{index}"
        step_no = bindings.add(
            f"{prefix}.step_no",
            f"context.operation_sequence.{index}.step_no",
            "step_no",
            "cargo",
            cargo_id,
            "integer",
            "步",
        )
        cargo = bindings.add(
            f"{prefix}.cargo_id",
            f"context.operation_sequence.{index}.cargo_id",
            "cargo_id",
            "cargo",
            cargo_id,
            "string",
        )
        vehicle = bindings.add(
            f"{prefix}.vehicle_id",
            f"context.operation_sequence.{index}.vehicle_id",
            "vehicle_id",
            "vehicle",
            vehicle_id,
            "string",
        )
        x = bindings.add(
            f"{prefix}.coordinate.x",
            f"context.operation_sequence.{index}.x",
            "coordinate_x",
            "cargo",
            cargo_id,
            "number",
            "cm",
        )
        y = bindings.add(
            f"{prefix}.coordinate.y",
            f"context.operation_sequence.{index}.y",
            "coordinate_y",
            "cargo",
            cargo_id,
            "number",
            "cm",
        )
        z = bindings.add(
            f"{prefix}.coordinate.z",
            f"context.operation_sequence.{index}.z",
            "coordinate_z",
            "cargo",
            cargo_id,
            "number",
            "cm",
        )
        orientation = bindings.add(
            f"{prefix}.orientation",
            f"context.operation_sequence.{index}.orientation",
            "orientation",
            "cargo",
            cargo_id,
            "integer",
        )
        load_seq = bindings.add(
            f"{prefix}.load_seq",
            f"context.operation_sequence.{index}.load_seq",
            "load_seq",
            "cargo",
            cargo_id,
            "integer",
        )
        unload_seq = bindings.add(
            f"{prefix}.unload_seq",
            f"context.operation_sequence.{index}.unload_seq",
            "unload_seq",
            "cargo",
            cargo_id,
            "integer",
        )
        segments = [
            _text("第 "),
            _fact(step_no),
            _text(" 步：货物 "),
            _fact(cargo),
            _text(" 装入车辆 "),
            _fact(vehicle),
            _text("，坐标 ("),
            _fact(x),
            _text(", "),
            _fact(y),
            _text(", "),
            _fact(z),
            _text(")，姿态 "),
            _fact(orientation),
            _text("，load_seq="),
            _fact(load_seq),
            _text("，unload_seq="),
            _fact(unload_seq),
            _text("。"),
        ]
        claims.append(
            _claim(
                f"operation-step-{index + 1}",
                "operation_step",
                "operation",
                [cargo_id, vehicle_id],
                [f"context.operation_sequence.{index}"],
                segments,
            )
        )

    audience_label = bindings.add(
        "summary.audience", "context.status", "status", "decision", "decision", "string"
    )
    summary_segments = [
        _text(
            {
                "dispatcher": "调度解释：状态 ",
                "manager": "管理摘要：状态 ",
                "driver": "司机说明：状态 ",
                "operation": "现场作业说明：状态 ",
                "reviewer": "审核说明：状态 ",
            }[audience]
        ),
        _fact(audience_label),
        _text("。"),
    ]
    evidence_refs = sorted({ref for claim in claims for ref in claim["evidence_refs"]})
    return {
        "explanation_version": EXPLANATION_VERSION,
        "audience": audience,
        "claims": claims,
        "bindings": bindings.bindings,
        "evidence": {ref: context.resolve(ref) for ref in evidence_refs},
        "summary_segments": summary_segments,
    }
