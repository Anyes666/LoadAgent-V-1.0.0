"""Frozen 5+20+5+5 shadow-trial contract with an append-only evidence chain."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence


SHADOW_TRIAL_VERSION = "loadagent-shadow-trial-v1"
SPLIT_COUNTS = {"PILOT": 5, "DEVELOPMENT": 20, "VALIDATION": 5, "HOLDOUT": 5}
TRIAL_STATUSES = {
    "COMPLETE_FEASIBLE",
    "PARTIAL_FEASIBLE",
    "FORMALLY_INFEASIBLE",
    "ALGORITHM_NOT_SOLVED",
    "TIME_BUDGET_EXCEEDED_WITH_SAFE_RESULT",
    "TIME_BUDGET_EXCEEDED",
    "INVALID_INPUT",
    "EXECUTION_FAILED",
}
_HEX = set("0123456789ABCDEF")


def _issue(code: str, path: str, detail: str = "") -> dict[str, str]:
    return {"code": code, "path": path, "detail": detail}


def _sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest().upper()


def _valid_sha256(value: Any) -> bool:
    text = str(value or "").strip().upper()
    return len(text) == 64 and all(char in _HEX for char in text)


def _batch_rank(dataset_version: str, batch_id: str) -> str:
    return hashlib.sha256(f"{dataset_version}\0{batch_id}".encode("utf-8")).hexdigest()


def _audit_hypotheses(hypotheses: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    by_id = {str(item.get("hypothesis_id") or "").upper(): item for item in hypotheses}
    if set(by_id) != {"H1", "H2", "H3"} or len(hypotheses) != 3:
        issues.append(_issue("H1_H2_H3_REQUIRED", "hypotheses"))
    for hypothesis_id, item in by_id.items():
        for field in ("metric", "direction", "threshold", "hard_gates"):
            if item.get(field) in (None, "", []):
                issues.append(
                    _issue("MISSING_HYPOTHESIS_FIELD", f"hypotheses.{hypothesis_id}.{field}")
                )
    return issues


def freeze_shadow_trial(
    batches: Sequence[Mapping[str, Any]],
    *,
    dataset_version: str,
    hypotheses: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    rows = [dict(batch) for batch in batches]
    issues = _audit_hypotheses(hypotheses)
    if not str(dataset_version or "").strip():
        issues.append(_issue("MISSING_VALUE", "dataset_version"))
    if len(rows) != sum(SPLIT_COUNTS.values()):
        issues.append(
            _issue(
                "ELIGIBLE_BATCH_COUNT_MISMATCH",
                "batches",
                f"required=35,actual={len(rows)}",
            )
        )
    batch_ids = [str(row.get("batch_id") or "").strip() for row in rows]
    if any(not batch_id for batch_id in batch_ids):
        issues.append(_issue("MISSING_BATCH_ID", "batches"))
    if len(batch_ids) != len(set(batch_ids)):
        issues.append(_issue("DUPLICATE_BATCH_ID", "batches"))
    for index, row in enumerate(rows):
        path = f"batches[{index}]"
        if str(row.get("source_class") or "").upper() != "REAL_HISTORY":
            issues.append(_issue("SOURCE_NOT_REAL_HISTORY", f"{path}.source_class"))
        for field in ("provenance_status", "deidentification_status", "permission_status"):
            if str(row.get(field) or "").upper() != "VERIFIED":
                issues.append(_issue("EVIDENCE_NOT_VERIFIED", f"{path}.{field}"))
        for field in (
            "cargo_sha256",
            "vehicle_pool_sha256",
            "constraints_sha256",
            "full_cost_sha256",
        ):
            if not _valid_sha256(row.get(field)):
                issues.append(_issue("INVALID_SHA256", f"{path}.{field}"))
    if issues:
        return {
            "schema_version": SHADOW_TRIAL_VERSION,
            "status": "BLOCKED_DATA_ACCESS",
            "dataset_version": dataset_version,
            "required_batch_count": 35,
            "actual_batch_count": len(rows),
            "issues": issues,
        }

    ordered = sorted(rows, key=lambda row: _batch_rank(dataset_version, row["batch_id"]))
    assignments: dict[str, list[dict[str, Any]]] = {}
    cursor = 0
    for split, count in SPLIT_COUNTS.items():
        assigned = []
        for row in ordered[cursor : cursor + count]:
            assigned.append({**row, "split": split})
        assignments[split] = assigned
        cursor += count
    manifest_body = {
        "schema_version": SHADOW_TRIAL_VERSION,
        "dataset_version": dataset_version,
        "split_unit": "WHOLE_BUSINESS_BATCH",
        "split_counts": SPLIT_COUNTS,
        "hypotheses": [dict(item) for item in hypotheses],
        "assignments": assignments,
        "holdout_policy": "ONE_FORMAL_EXECUTION_NO_TUNING",
        "candidate_lock": None,
    }
    return {
        **manifest_body,
        "status": "DATASET_FROZEN",
        "manifest_sha256": _sha256(manifest_body),
        "issues": [],
    }


def _batch_index(manifest: Mapping[str, Any]) -> dict[str, str]:
    return {
        str(batch["batch_id"]): split
        for split, batches in (manifest.get("assignments") or {}).items()
        for batch in batches
    }


def shadow_trial_manifest_view(
    manifest: Mapping[str, Any],
    *,
    access_scope: str,
) -> dict[str, Any]:
    """Return the least-privileged split view for a trial participant."""
    scope = str(access_scope or "").strip().upper()
    visible_by_scope = {
        "PUBLIC_SUMMARY": set(),
        "PILOT": {"PILOT"},
        "DEVELOPMENT": {"PILOT", "DEVELOPMENT"},
        "VALIDATION": {"PILOT", "DEVELOPMENT", "VALIDATION"},
        "HOLDOUT_EXECUTOR": set(SPLIT_COUNTS),
        "INTERNAL_AUDITOR": set(SPLIT_COUNTS),
    }
    if scope not in visible_by_scope:
        raise ValueError("shadow_trial_access_scope_invalid")
    visible = visible_by_scope[scope]
    assignments = manifest.get("assignments") or {}
    split_views: dict[str, Any] = {}
    for split, required_count in SPLIT_COUNTS.items():
        rows = assignments.get(split) or []
        if split in visible:
            split_views[split] = [dict(row) for row in rows]
        else:
            split_views[split] = {
                "status": "REDACTED",
                "required_count": required_count,
                "assignment_count": len(rows),
            }
    body = {
        "schema_version": SHADOW_TRIAL_VERSION,
        "status": manifest.get("status"),
        "dataset_version": manifest.get("dataset_version"),
        "access_scope": scope,
        "split_counts": dict(SPLIT_COUNTS),
        "assignments": split_views,
        "manifest_sha256": manifest.get("manifest_sha256"),
        "candidate_lock_sha256": manifest.get("candidate_lock_sha256"),
    }
    return {**body, "view_sha256": _sha256(body)}


def verify_event_chain(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    previous = "0" * 64
    issues: list[dict[str, str]] = []
    for index, raw in enumerate(events):
        event = dict(raw)
        event_hash = str(event.pop("event_sha256", "")).upper()
        if event.get("sequence") != index + 1:
            issues.append(_issue("SEQUENCE_MISMATCH", f"events[{index}].sequence"))
        if str(event.get("previous_event_sha256") or "").upper() != previous:
            issues.append(
                _issue("PREVIOUS_HASH_MISMATCH", f"events[{index}].previous_event_sha256")
            )
        expected = _sha256(event)
        if event_hash != expected:
            issues.append(_issue("EVENT_HASH_MISMATCH", f"events[{index}].event_sha256"))
        previous = event_hash
    return {
        "status": "VERIFIED" if not issues else "TAMPERED",
        "event_count": len(events),
        "head_sha256": previous,
        "issues": issues,
    }


def append_trial_event(
    manifest: Mapping[str, Any],
    existing_events: Sequence[Mapping[str, Any]],
    event: Mapping[str, Any],
) -> dict[str, Any]:
    if manifest.get("status") not in {"DATASET_FROZEN", "CANDIDATE_LOCKED"}:
        raise ValueError("trial_manifest_not_frozen")
    chain = verify_event_chain(existing_events)
    if chain["status"] != "VERIFIED":
        raise ValueError("trial_event_chain_tampered")
    value = dict(event)
    batch_id = str(value.get("batch_id") or "")
    expected_split = _batch_index(manifest).get(batch_id)
    if expected_split is None:
        raise ValueError("batch_not_in_frozen_trial")
    split = str(value.get("split") or "").upper()
    if split != expected_split:
        raise ValueError("trial_split_mismatch")
    if str(value.get("status") or "").upper() not in TRIAL_STATUSES:
        raise ValueError("invalid_trial_status")
    for field in (
        "event_id",
        "algorithm_sha256",
        "config_sha256",
        "evidence_sha256",
    ):
        if field == "event_id":
            if not str(value.get(field) or ""):
                raise ValueError("missing_event_id")
        elif not _valid_sha256(value.get(field)):
            raise ValueError(f"invalid_{field}")
    if any(str(row.get("event_id")) == str(value["event_id"]) for row in existing_events):
        raise ValueError("duplicate_event_id")
    prior_for_batch = [row for row in existing_events if row.get("batch_id") == batch_id]
    attempt = value.get("attempt_no")
    if (
        isinstance(attempt, bool)
        or not isinstance(attempt, int)
        or attempt != len(prior_for_batch) + 1
    ):
        raise ValueError("attempt_number_mismatch")
    for field in ("manual_adjustment_count", "hard_failure_count"):
        number = value.get(field)
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise ValueError(f"invalid_{field}")
    for field in ("runtime_seconds", "peak_memory_mb"):
        number = value.get(field)
        if isinstance(number, bool) or not isinstance(number, (int, float)) or number < 0:
            raise ValueError(f"invalid_{field}")
    for field in (
        "actual_execution_status",
        "actual_vehicle_ids",
        "actual_departure_at",
        "actual_total_cost_yuan",
        "non_execution_reason",
    ):
        if field not in value:
            raise ValueError(f"missing_{field}")
    if str(value["actual_execution_status"]).upper() not in {
        "NOT_EXECUTED_SHADOW",
        "VERIFIED_EXECUTED",
        "EXECUTION_FAILED",
    }:
        raise ValueError("invalid_actual_execution_status")

    if split in {"VALIDATION", "HOLDOUT"}:
        lock = manifest.get("candidate_lock")
        if not isinstance(lock, Mapping):
            raise ValueError("candidate_not_locked")
        if value["algorithm_sha256"].upper() != str(lock["algorithm_sha256"]).upper():
            raise ValueError("candidate_algorithm_lock_mismatch")
        if value["config_sha256"].upper() != str(lock["config_sha256"]).upper():
            raise ValueError("candidate_config_lock_mismatch")
        if prior_for_batch:
            raise ValueError(f"{split.lower()}_batch_already_executed")
    if split == "HOLDOUT":
        formal_id = str(value.get("formal_execution_id") or "")
        if not formal_id:
            raise ValueError("missing_formal_execution_id")
        prior_ids = {
            str(row.get("formal_execution_id") or "")
            for row in existing_events
            if row.get("split") == "HOLDOUT"
        }
        if prior_ids and prior_ids != {formal_id}:
            raise ValueError("holdout_formal_execution_id_mismatch")

    enriched = {
        **value,
        "split": split,
        "status": str(value["status"]).upper(),
        "sequence": len(existing_events) + 1,
        "previous_event_sha256": chain["head_sha256"],
    }
    enriched["event_sha256"] = _sha256(enriched)
    return enriched


def lock_candidate_for_validation(
    manifest: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    *,
    algorithm_sha256: str,
    config_sha256: str,
    development_evidence_sha256: str,
) -> dict[str, Any]:
    if manifest.get("status") != "DATASET_FROZEN" or manifest.get("candidate_lock") is not None:
        raise ValueError("candidate_lock_not_allowed")
    if verify_event_chain(events)["status"] != "VERIFIED":
        raise ValueError("trial_event_chain_tampered")
    for value, name in (
        (algorithm_sha256, "algorithm_sha256"),
        (config_sha256, "config_sha256"),
        (development_evidence_sha256, "development_evidence_sha256"),
    ):
        if not _valid_sha256(value):
            raise ValueError(f"invalid_{name}")
    attempted = {str(event["batch_id"]) for event in events if event.get("split") == "DEVELOPMENT"}
    expected = {str(batch["batch_id"]) for batch in manifest["assignments"]["DEVELOPMENT"]}
    if attempted != expected:
        raise ValueError("development_coverage_incomplete")
    lock = {
        "algorithm_sha256": algorithm_sha256.upper(),
        "config_sha256": config_sha256.upper(),
        "development_evidence_sha256": development_evidence_sha256.upper(),
        "event_chain_head_sha256": verify_event_chain(events)["head_sha256"],
    }
    result = dict(manifest)
    result["candidate_lock"] = lock
    result["status"] = "CANDIDATE_LOCKED"
    result["candidate_lock_sha256"] = _sha256(lock)
    return result


def summarize_shadow_trial(
    manifest: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    chain = verify_event_chain(events)
    if chain["status"] != "VERIFIED":
        return {"status": "TAMPERED", "chain": chain}
    split_summaries: dict[str, dict[str, Any]] = {}
    for split, required in SPLIT_COUNTS.items():
        rows = [event for event in events if event.get("split") == split]
        attempted = {str(event.get("batch_id")) for event in rows}
        split_summaries[split] = {
            "required_batch_count": required,
            "attempted_batch_count": len(attempted),
            "event_count": len(rows),
            "failure_or_partial_count": sum(
                1 for event in rows if event.get("status") != "COMPLETE_FEASIBLE"
            ),
            "timeout_count": sum(
                1
                for event in rows
                if str(event.get("status") or "").startswith("TIME_BUDGET_EXCEEDED")
            ),
            "hard_failure_count": sum(int(event.get("hard_failure_count") or 0) for event in rows),
            "manual_adjustment_count": sum(
                int(event.get("manual_adjustment_count") or 0) for event in rows
            ),
        }
    holdout = split_summaries["HOLDOUT"]
    if manifest.get("status") != "CANDIDATE_LOCKED":
        status = "CANDIDATE_NOT_LOCKED"
    elif holdout["attempted_batch_count"] == 0:
        status = "HOLDOUT_NOT_RUN"
    elif holdout["attempted_batch_count"] < SPLIT_COUNTS["HOLDOUT"]:
        status = "HOLDOUT_INCOMPLETE"
    elif holdout["failure_or_partial_count"] or holdout["hard_failure_count"]:
        status = "HOLDOUT_NO_GO"
    else:
        status = "HOLDOUT_EVIDENCE_COMPLETE"
    return {
        "schema_version": SHADOW_TRIAL_VERSION,
        "status": status,
        "chain": chain,
        "splits": split_summaries,
    }
