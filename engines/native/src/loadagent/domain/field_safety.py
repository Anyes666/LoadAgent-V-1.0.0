"""Deterministic on-site safety evidence and signed release gate."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping


FIELD_SAFETY_VERSION = "loadagent-field-safety-v2"
_HEX = set("0123456789ABCDEF")
_ADMISSION_STATUSES = {"NOT_PRESENT", "APPROVED"}
_SIGNER_ROLES = {"SAFETY_OFFICER", "LOADING_SUPERVISOR"}


def _issue(code: str, path: str, severity: str, detail: str = "") -> dict[str, str]:
    return {"code": code, "path": path, "severity": severity, "detail": detail}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if isinstance(value, int) or str(value).strip() == str(result) else None


def _valid_sha256(value: Any) -> bool:
    text = str(value or "").strip().upper()
    return len(text) == 64 and all(char in _HEX for char in text)


def _evidence_section(
    value: Any,
    path: str,
    issues: list[dict[str, str]],
    *,
    allowed_statuses: set[str],
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        issues.append(_issue("MISSING_FIELD_EVIDENCE", path, "MISSING"))
        return {}
    if str(value.get("status") or "").upper() not in allowed_statuses:
        issues.append(_issue("FIELD_EVIDENCE_NOT_VERIFIED", f"{path}.status", "MISSING"))
    if not _valid_sha256(value.get("evidence_sha256")):
        issues.append(_issue("INVALID_SHA256", f"{path}.evidence_sha256", "MISSING"))
    return value


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest().upper()


def assess_field_release(
    evidence: Mapping[str, Any] | None,
    *,
    plan_fingerprint: str,
    engine_decision: Mapping[str, Any],
    planning_safety_status: str,
) -> dict[str, Any]:
    value = dict(evidence or {})
    issues: list[dict[str, str]] = []
    complete_plan = bool(
        engine_decision.get("executable")
        and str(engine_decision.get("status") or "") == "complete_safe_plan"
        and not (engine_decision.get("unplaced_df") or [])
        and int((engine_decision.get("risk_summary") or {}).get("hard_fail_count", 0) or 0) == 0
        and str(planning_safety_status).upper() == "OK"
    )
    if not complete_plan:
        issues.append(_issue("PLANNING_SAFETY_GATE_NOT_PASSED", "engine_decision", "BLOCK"))
    if not _valid_sha256(plan_fingerprint):
        issues.append(_issue("INVALID_PLAN_FINGERPRINT", "plan_fingerprint", "MISSING"))
    observed_plan_fingerprint = str(value.get("plan_fingerprint") or "").upper()
    if not observed_plan_fingerprint:
        issues.append(_issue("MISSING_PLAN_FINGERPRINT", "plan_fingerprint", "MISSING"))
    elif observed_plan_fingerprint != str(plan_fingerprint).upper():
        issues.append(_issue("PLAN_FINGERPRINT_MISMATCH", "plan_fingerprint", "BLOCK"))

    dimensions = _evidence_section(
        value.get("measured_dimensions"),
        "measured_dimensions",
        issues,
        allowed_statuses={"VERIFIED"},
    )
    planned_count = _integer(dimensions.get("planned_piece_count"))
    measured_count = _integer(dimensions.get("measured_piece_count"))
    deviation = _number(dimensions.get("max_dimension_deviation_ratio"))
    tolerance = _number(dimensions.get("tolerance_ratio"))
    if None in {planned_count, measured_count} or (planned_count or 0) <= 0:
        issues.append(_issue("INVALID_DIMENSION_COUNTS", "measured_dimensions", "MISSING"))
    elif measured_count != planned_count:
        issues.append(_issue("DIMENSION_MEASUREMENT_INCOMPLETE", "measured_dimensions", "BLOCK"))
    if deviation is None or tolerance is None or deviation < 0 or tolerance < 0:
        issues.append(_issue("INVALID_DIMENSION_TOLERANCE", "measured_dimensions", "MISSING"))
    elif deviation > tolerance + 1e-12:
        issues.append(_issue("MEASURED_DIMENSION_OUT_OF_TOLERANCE", "measured_dimensions", "BLOCK"))

    weighbridge = _evidence_section(
        value.get("weighbridge"),
        "weighbridge",
        issues,
        allowed_statuses={"VERIFIED"},
    )
    gross = _number(weighbridge.get("gross_weight_kg"))
    tare = _number(weighbridge.get("tare_weight_kg"))
    net = _number(weighbridge.get("net_weight_kg"))
    planned_weight = _number(weighbridge.get("planned_weight_kg"))
    weight_tolerance = _number(weighbridge.get("tolerance_kg"))
    if any(
        number is None or number < 0
        for number in (gross, tare, net, planned_weight, weight_tolerance)
    ):
        issues.append(_issue("INVALID_WEIGHBRIDGE_VALUES", "weighbridge", "MISSING"))
    elif gross < tare:
        issues.append(_issue("WEIGHBRIDGE_GROSS_BELOW_TARE", "weighbridge", "BLOCK"))
    else:
        assert gross is not None and tare is not None and net is not None
        assert planned_weight is not None and weight_tolerance is not None
        if abs((gross - tare) - net) > weight_tolerance + 1e-9:
            issues.append(_issue("WEIGHBRIDGE_NET_INCONSISTENT", "weighbridge", "BLOCK"))
        if abs(net - planned_weight) > weight_tolerance + 1e-9:
            issues.append(_issue("PLANNED_WEIGHT_OUT_OF_TOLERANCE", "weighbridge", "BLOCK"))

    axle = _evidence_section(
        value.get("axle_loads"),
        "axle_loads",
        issues,
        allowed_statuses={"VERIFIED"},
    )
    axles = axle.get("axles")
    if not isinstance(axles, list) or not axles:
        issues.append(_issue("MISSING_AXLE_MEASUREMENTS", "axle_loads.axles", "MISSING"))
    else:
        for index, item in enumerate(axles):
            actual = _number(item.get("actual_kg")) if isinstance(item, Mapping) else None
            limit = _number(item.get("limit_kg")) if isinstance(item, Mapping) else None
            if actual is None or limit is None or actual < 0 or limit <= 0:
                issues.append(
                    _issue("INVALID_AXLE_MEASUREMENT", f"axle_loads.axles[{index}]", "MISSING")
                )
            elif actual > limit + 1e-9:
                issues.append(
                    _issue("AXLE_LOAD_LIMIT_EXCEEDED", f"axle_loads.axles[{index}]", "BLOCK")
                )

    center = _evidence_section(
        value.get("center_of_gravity"),
        "center_of_gravity",
        issues,
        allowed_statuses={"VERIFIED"},
    )
    bounds = center.get("allowed_bounds")
    if not isinstance(bounds, Mapping):
        issues.append(
            _issue(
                "MISSING_CENTER_OF_GRAVITY_BOUNDS", "center_of_gravity.allowed_bounds", "MISSING"
            )
        )
    else:
        for axis in ("x", "y", "z"):
            actual = _number(center.get(f"{axis}_m"))
            lower = _number(bounds.get(f"{axis}_min_m"))
            upper = _number(bounds.get(f"{axis}_max_m"))
            if actual is None or lower is None or upper is None or lower > upper:
                issues.append(
                    _issue(
                        "INVALID_CENTER_OF_GRAVITY_VALUE", f"center_of_gravity.{axis}", "MISSING"
                    )
                )
            elif not lower - 1e-9 <= actual <= upper + 1e-9:
                issues.append(
                    _issue("CENTER_OF_GRAVITY_OUT_OF_BOUNDS", f"center_of_gravity.{axis}", "BLOCK")
                )

    lashing = _evidence_section(
        value.get("lashing"),
        "lashing",
        issues,
        allowed_statuses={"PASS"},
    )
    required_points = _integer(lashing.get("required_points"))
    verified_points = _integer(lashing.get("verified_points"))
    if required_points is None or verified_points is None or required_points < 0:
        issues.append(_issue("INVALID_LASHING_COUNTS", "lashing", "MISSING"))
    elif verified_points < required_points:
        issues.append(_issue("LASHING_INCOMPLETE", "lashing", "BLOCK"))

    compression = _evidence_section(
        value.get("packaging_compression"),
        "packaging_compression",
        issues,
        allowed_statuses={"PASS"},
    )
    assessed = _integer(compression.get("assessed_piece_count"))
    compression_planned = _integer(compression.get("planned_piece_count"))
    if assessed is None or compression_planned is None or compression_planned <= 0:
        issues.append(_issue("INVALID_COMPRESSION_COUNTS", "packaging_compression", "MISSING"))
    elif assessed != compression_planned:
        issues.append(_issue("PACKAGING_COMPRESSION_INCOMPLETE", "packaging_compression", "BLOCK"))

    for field in ("hazardous_goods", "liquid_cargo", "irregular_cargo"):
        section = _evidence_section(
            value.get(field),
            field,
            issues,
            allowed_statuses=_ADMISSION_STATUSES,
        )
        if str(section.get("status") or "").upper() not in _ADMISSION_STATUSES:
            continue
        if (
            str(section.get("status") or "").upper() == "APPROVED"
            and not str(section.get("approval_reference") or "").strip()
        ):
            issues.append(
                _issue("MISSING_ADMISSION_REFERENCE", f"{field}.approval_reference", "MISSING")
            )

    hard_block = any(issue["severity"] == "BLOCK" for issue in issues)
    missing = any(issue["severity"] == "MISSING" for issue in issues)
    signature = value.get("signature")
    signature_valid = False
    if signature is not None:
        if not isinstance(signature, Mapping):
            issues.append(_issue("INVALID_SIGNATURE", "signature", "MISSING"))
        else:
            signature_valid = bool(
                str(signature.get("signer_id") or "").strip()
                and str(signature.get("signer_role") or "").upper() in _SIGNER_ROLES
                and str(signature.get("signed_at") or "").strip()
                and _valid_sha256(signature.get("signature_sha256"))
                and str(signature.get("signed_plan_fingerprint") or "").upper()
                == str(plan_fingerprint).upper()
            )
            if not signature_valid:
                issues.append(_issue("INVALID_SIGNATURE", "signature", "MISSING"))
                missing = True

    if hard_block:
        status = "BLOCK"
    elif missing:
        status = "BLOCKED_DATA_ACCESS"
    elif not signature_valid:
        status = "AWAITING_SIGNATURE"
    else:
        status = "SIGNED_RELEASE"
    release_allowed = status == "SIGNED_RELEASE"
    return {
        "schema_version": FIELD_SAFETY_VERSION,
        "status": status,
        "eligible_for_signature": not hard_block and not missing,
        "release_allowed": release_allowed,
        "hard_block_count": sum(issue["severity"] == "BLOCK" for issue in issues),
        "missing_evidence_count": sum(issue["severity"] == "MISSING" for issue in issues),
        "issues": issues,
        "authorization_sha256": _canonical_sha256(value) if release_allowed else None,
    }
