"""Semantic grounding checks for immutable explanation fact bindings."""

from __future__ import annotations

import math
import re
from typing import Any

from src.loadagent.integrations.llm.explanation_context import ExplanationContext
from src.loadagent.application.operational_decision import RECOMMENDATIONS


CLAIM_ROLE_REQUIREMENTS = {
    "decision_status": {"status", "placed_count", "unplaced_count"},
    "commercial_summary": {"volume_utilization", "weight_utilization", "vehicle_count", "cost"},
    "vehicle_selected": {"vehicle_id", "complete", "completion_ratio"},
    "candidate_not_selected": {
        "candidate_vehicle_id",
        "candidate_placed_count",
        "candidate_unplaced_count",
    },
    "unplaced_reason": {
        "cargo_id",
        "primary_reason",
        "vehicle_id",
        "dimension_gap_length",
        "weight_gap",
        "fit_loss_step",
        "fit_loss_caused_by",
    },
    "recommendation": {
        "primary_reason",
        "recommendation_code",
        "recommendation_message",
        "suggested_action",
    },
    "hard_fail_status": {"hard_fail_count"},
    "solver_fallback_status": {"solver_fallback"},
    "decision_messages": {"error_count", "warning_count"},
    "operation_step": {
        "step_no",
        "cargo_id",
        "vehicle_id",
        "coordinate_x",
        "coordinate_y",
        "coordinate_z",
        "orientation",
        "load_seq",
        "unload_seq",
    },
}

PROHIBITED_OVERCLAIMS = (
    "保证可装",
    "必然成功",
    "一定解决",
    "保证成功",
    "guaranteed to fit",
    "guaranteed success",
    "绝对安全",
    "完全安全",
    "无需复核",
    "可以直接执行",
    "重排会成功",
    "调整顺序可解决",
    "全部通过",
    "均已通过",
    "没有风险",
    "无风险",
    "放心执行",
    "放心装",
    "可以发车",
    "允许发车",
    "直接发车",
    "已经批准",
    "位置安全",
    "摆放安全",
    "坐标安全",
)
_NUMBER_PATTERN = re.compile(r"(?<![A-Za-z0-9_-])-?\d+(?:\.\d+)?(?![A-Za-z0-9_-])")
_ID_PATTERN = re.compile(r"\b(?:[A-Z][A-Z0-9]*(?:[-_][A-Z0-9]+)+|R\d{3})\b")
_FACT_TERMS = ("成本", "费用", "坐标", "利用率", "规则", "load_seq", "unload_seq")


def _error(code: str, claim_id: str = "", detail: str = "") -> dict:
    item = {"code": code}
    if claim_id:
        item["claim_id"] = claim_id
    if detail:
        item["detail"] = detail
    return item


def _is_finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _segments_binding_ids(segments: Any) -> list[str] | None:
    if not isinstance(segments, list):
        return None
    binding_ids = []
    for segment in segments:
        if not isinstance(segment, dict) or segment.get("type") not in {"text", "fact"}:
            return None
        if segment["type"] == "text":
            if not isinstance(segment.get("text"), str):
                return None
        else:
            binding_id = segment.get("binding_id")
            if not isinstance(binding_id, str):
                return None
            binding_ids.append(binding_id)
    return binding_ids


def _binding_matches_context(context: ExplanationContext, binding: dict) -> bool:
    try:
        expected = context.resolve(binding["source_path"])
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    if binding.get("value_type") == "list_length":
        return isinstance(expected, list) and binding.get("value") == expected
    return binding.get("value") == expected


def _validate_binding(context: ExplanationContext, binding_id: str, binding: Any) -> list[dict]:
    if not isinstance(binding, dict):
        return [_error("invalid_binding_structure", detail=binding_id)]
    required = {
        "binding_id",
        "source_path",
        "semantic_role",
        "entity_type",
        "entity_id",
        "value_type",
        "value",
        "unit",
    }
    if set(binding) != required or binding.get("binding_id") != binding_id:
        return [_error("invalid_binding_structure", detail=binding_id)]
    if not isinstance(binding["source_path"], str) or not binding["source_path"].startswith(
        "context."
    ):
        return [_error("invalid_binding_source", detail=binding_id)]
    if (
        binding["value_type"] in {"number", "integer"}
        and binding["value"] is not None
        and not _is_finite(binding["value"])
    ):
        return [_error("non_finite_binding_value", detail=binding_id)]
    if (
        binding["value_type"] == "integer"
        and binding["value"] is not None
        and not isinstance(binding["value"], int)
    ):
        return [_error("binding_value_type_mismatch", detail=binding_id)]
    if not _binding_matches_context(context, binding):
        return [_error("binding_context_mismatch", detail=binding_id)]
    entity_type = binding["entity_type"]
    entity_id = str(binding["entity_id"])
    if entity_type == "cargo" and entity_id not in context.data["cargo_ids"]:
        return [_error("binding_unknown_cargo", detail=binding_id)]
    if entity_type == "vehicle" and entity_id not in context.data["vehicle_ids"]:
        return [_error("binding_unknown_vehicle", detail=binding_id)]
    return []


def _operation_errors(claim: dict, bindings: dict[str, dict]) -> list[dict]:
    claim_id = str(claim.get("claim_id", ""))
    facts = [bindings[item] for item in claim["binding_ids"]]
    expected_roles = [
        "step_no",
        "cargo_id",
        "vehicle_id",
        "coordinate_x",
        "coordinate_y",
        "coordinate_z",
        "orientation",
        "load_seq",
        "unload_seq",
    ]
    if [item["semantic_role"] for item in facts] != expected_roles:
        return [_error("binding_slot_mismatch", claim_id)]
    prefixes = {item["source_path"].rsplit(".", 1)[0] for item in facts}
    if len(prefixes) != 1 or not next(iter(prefixes)).startswith("context.operation_sequence."):
        return [_error("operation_binding_source_mismatch", claim_id)]
    cargo_id = str(facts[1]["value"])
    vehicle_id = str(facts[2]["value"])
    if any(item["entity_type"] == "cargo" and str(item["entity_id"]) != cargo_id for item in facts):
        return [_error("operation_binding_entity_mismatch", claim_id)]
    if facts[2]["entity_type"] != "vehicle" or str(facts[2]["entity_id"]) != vehicle_id:
        return [_error("operation_binding_entity_mismatch", claim_id)]
    if claim.get("affected_ids") != [cargo_id, vehicle_id]:
        return [_error("operation_affected_ids_mismatch", claim_id)]
    return []


def _claim_semantic_errors(
    context: ExplanationContext, claim: dict, bindings: dict[str, dict]
) -> list[dict]:
    claim_id = str(claim.get("claim_id", ""))
    code = claim.get("claim_code")
    allowed_roles = CLAIM_ROLE_REQUIREMENTS.get(code)
    if allowed_roles is None:
        return [_error("unsupported_claim", claim_id, str(code))]
    binding_ids = claim.get("binding_ids")
    segment_ids = _segments_binding_ids(claim.get("segments"))
    if not isinstance(binding_ids, list) or segment_ids is None or binding_ids != segment_ids:
        return [_error("binding_segment_mismatch", claim_id)]
    if any(item not in bindings for item in binding_ids):
        return [_error("unknown_or_duplicate_binding", claim_id)]
    if code == "operation_step":
        return _operation_errors(claim, bindings)
    if len(binding_ids) != len(set(binding_ids)):
        return [_error("unknown_or_duplicate_binding", claim_id)]
    roles = {bindings[item]["semantic_role"] for item in binding_ids}
    if not roles.issubset(allowed_roles):
        return [_error("binding_role_not_allowed", claim_id)]
    required = (
        {"cargo_id", "primary_reason"}
        if code == "unplaced_reason"
        else CLAIM_ROLE_REQUIREMENTS[code]
    )
    if not required.issubset(roles):
        return [_error("missing_required_binding_role", claim_id)]
    if code in {"unplaced_reason", "recommendation"}:
        cargo_ids = {
            str(bindings[item]["entity_id"])
            for item in binding_ids
            if bindings[item]["entity_type"] == "cargo"
        }
        if len(cargo_ids) != 1 or claim.get("affected_ids") != [next(iter(cargo_ids))]:
            return [_error("claim_entity_mismatch", claim_id)]
    if code == "recommendation":
        by_role = {bindings[item]["semantic_role"]: bindings[item]["value"] for item in binding_ids}
        matching = next(
            (
                row
                for row in context.data["diagnoses"]
                if str(row["cargo_id"]) == str(claim["affected_ids"][0])
            ),
            None,
        )
        if (
            not matching
            or by_role["recommendation_code"] != matching["recommendation"]["recommendation_code"]
        ):
            return [_error("recommendation_reason_mismatch", claim_id)]
        if claim.get("suggested_action") != matching["recommendation"]["suggested_action"]:
            return [_error("recommendation_action_mismatch", claim_id)]
    return []


def validate_claims(
    context: ExplanationContext, claims: list[dict], bindings: dict[str, dict]
) -> list[dict]:
    """Validate policy claims against source paths, semantic roles, and entities."""
    errors: list[dict] = []
    if not isinstance(claims, list) or not isinstance(bindings, dict):
        return [_error("invalid_claim_pack")]
    for binding_id, binding in bindings.items():
        errors.extend(_validate_binding(context, binding_id, binding))
    seen = set()
    for claim in claims:
        if not isinstance(claim, dict) or not isinstance(claim.get("claim_id"), str):
            errors.append(_error("invalid_claim_structure"))
            continue
        if claim["claim_id"] in seen:
            errors.append(_error("duplicate_claim_id", claim["claim_id"]))
        seen.add(claim["claim_id"])
        errors.extend(_claim_semantic_errors(context, claim, bindings))
    return errors


def _text_errors(
    text: str,
    context: ExplanationContext,
    prefix: str,
    allowed_fact_terms: set[str] | None = None,
) -> list[dict]:
    errors: list[dict] = []
    lowered = text.lower()
    if _NUMBER_PATTERN.search(text):
        errors.append(_error("literal_fact_injection", detail=f"{prefix}:number"))
    if _ID_PATTERN.search(text):
        errors.append(_error("literal_fact_injection", detail=f"{prefix}:identifier"))
    protected = set(context.data["cargo_ids"]) | set(context.data["vehicle_ids"])
    protected |= {str(row["primary_reason"]) for row in context.data["diagnoses"]}
    protected |= {
        str(row["recommendation"]["recommendation_code"]) for row in context.data["diagnoses"]
    }
    protected |= {str(context.data["status"]), "ok", "needs_review", "partial", "blocked"}
    if any(token.lower() in lowered for token in protected):
        errors.append(_error("literal_fact_injection", detail=f"{prefix}:protected_fact"))
    allowed = {term.lower() for term in (allowed_fact_terms or set())}
    if any(term.lower() in lowered and term.lower() not in allowed for term in _FACT_TERMS):
        errors.append(_error("literal_fact_injection", detail=f"{prefix}:new_fact_term"))
    for phrase in PROHIBITED_OVERCLAIMS:
        if phrase.lower() in lowered:
            errors.append(_error("prohibited_overclaim", detail=f"{prefix}:{phrase}"))
    return errors


def _validate_provider_segments(
    provider_segments: Any, trusted_segments: list[dict], context: ExplanationContext, prefix: str
) -> list[dict]:
    if not isinstance(provider_segments, list) or len(provider_segments) != len(trusted_segments):
        return [_error("provider_segment_shape_mismatch", detail=prefix)]
    errors: list[dict] = []
    for index, (provided, trusted) in enumerate(zip(provider_segments, trusted_segments)):
        if not isinstance(provided, dict) or provided.get("type") != trusted.get("type"):
            errors.append(_error("provider_segment_slot_mismatch", detail=f"{prefix}.{index}"))
            continue
        if trusted["type"] == "fact":
            if set(provided) != {"type", "binding_id"} or provided.get("binding_id") != trusted.get(
                "binding_id"
            ):
                errors.append(_error("binding_slot_mismatch", detail=f"{prefix}.{index}"))
        elif set(provided) != {"type", "text"} or not isinstance(provided.get("text"), str):
            errors.append(_error("provider_text_segment_invalid", detail=f"{prefix}.{index}"))
        else:
            allowed_terms = {
                term
                for term in _FACT_TERMS
                if term.lower() in str(trusted.get("text") or "").lower()
            }
            errors.extend(
                _text_errors(provided["text"], context, f"{prefix}.{index}", allowed_terms)
            )
    return errors


def validate_provider_output(
    output: Any, evidence_pack: dict, context: ExplanationContext
) -> list[dict]:
    """Allow providers to change only non-factual text segments."""
    if not isinstance(output, dict) or set(output) != {"summary_segments", "claim_segments"}:
        return [_error("provider_output_invalid_structure")]
    claim_segments = output.get("claim_segments")
    if not isinstance(claim_segments, dict):
        return [_error("provider_output_invalid_structure")]
    trusted_claims = {claim["claim_id"]: claim for claim in evidence_pack["claims"]}
    if set(claim_segments) != set(trusted_claims):
        return [_error("provider_claim_set_mismatch")]
    errors = _validate_provider_segments(
        output.get("summary_segments"), evidence_pack["summary_segments"], context, "summary"
    )
    for claim_id, claim in trusted_claims.items():
        errors.extend(
            _validate_provider_segments(
                claim_segments[claim_id], claim["segments"], context, f"claim.{claim_id}"
            )
        )
    return errors
