"""Isolated, default-off MES v2 shadow sidecar for the Planner path."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import pandas as pd

from experiments.commercial_loading_v1.contracts import canonical_frame_hash
from experiments.commercial_loading_v1.mes_validation import (
    MES_VALIDATION_VERSION,
    solve_relay_validation,
)
from experiments.commercial_loading_v2 import MES_V2_VERSION
from experiments.commercial_loading_v2.evaluation import (
    build_equal_fulfillment_record,
    compare_equal_fulfillment,
)
from experiments.commercial_loading_v2.fleet_compaction import (
    DEFAULT_RULE_CONFIG,
    run_fleet_compaction_v2,
)
from experiments.commercial_loading_v2.tail_compaction import compact_tail_vehicle_v2
from experiments.hybrid_loading_research.validation import canonical_placement_hash


SHADOW_STATUSES = {
    "SHADOW_SUCCESS",
    "SHADOW_TIMEOUT_WITH_SAFE_RESULT",
    "SHADOW_NOT_SOLVED",
    "SHADOW_RULE_INVALID",
    "SHADOW_INTERNAL_ERROR",
    "SHADOW_SKIPPED",
}


def mes_v2_shadow_enabled(config: Mapping[str, Any]) -> bool:
    section = config.get("mes_v2_shadow")
    return bool(isinstance(section, Mapping) and section.get("enabled") is True)


def _result_frame(result: Mapping[str, Any]) -> pd.DataFrame:
    frame = result.get("result_df")
    if isinstance(frame, pd.DataFrame):
        return frame.copy()
    return pd.DataFrame(result.get("result") or [])


def _official_summary(official_result: Mapping[str, Any]) -> dict[str, Any]:
    frame = _result_frame(official_result)
    return {
        "status": str(official_result.get("status", "UNKNOWN")),
        "solution_fingerprint": canonical_placement_hash(frame),
        "loaded_piece_count": len(frame),
        "used_vehicle_count": int(frame["vehicle_id"].nunique())
        if not frame.empty and "vehicle_id" in frame
        else 0,
        "rule_hard_failure_count": int(
            (official_result.get("metrics") or {}).get("hard_failure_count", 0) or 0
        ),
    }


def _record_summary(record: Mapping[str, Any]) -> dict[str, Any]:
    fields = (
        "algorithm_version",
        "termination_reason",
        "total_orders",
        "fully_fulfilled_orders",
        "partially_fulfilled_orders",
        "unfulfilled_orders",
        "order_fulfillment_rate",
        "total_pieces",
        "loaded_pieces",
        "piece_fulfillment_rate",
        "full_batch_complete",
        "used_vehicle_count",
        "volume_utilization",
        "weight_utilization",
        "balanced_utilization",
        "tail_volume_utilization",
        "tail_weight_utilization",
        "tail_balanced_utilization",
        "verified_cost",
        "cost_status",
        "rule_hard_failure_count",
        "warning_count",
        "unevaluated_count",
        "solver_elapsed",
        "validation_elapsed",
        "compaction_elapsed",
        "end_to_end_elapsed",
        "budget_exhausted",
        "solution_fingerprint",
    )
    return {field: record.get(field) for field in fields}


def _write_audit(audit_dir: Path, payload: Mapping[str, Any]) -> Path:
    audit_dir.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, default=str)
    audit_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest().upper()
    path = audit_dir / f"mes_v2_shadow_{audit_hash[:20]}.json"
    path.write_text(
        json.dumps(dict(payload), ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    return path


def _shadow_status(result: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    if int(record.get("rule_hard_failure_count", 0) or 0):
        return "SHADOW_RULE_INVALID"
    if record.get("termination_reason") == "ALGORITHM_NOT_SOLVED" or not int(
        record.get("loaded_pieces", 0) or 0
    ):
        return "SHADOW_NOT_SOLVED"
    if bool(record.get("budget_exhausted")):
        return "SHADOW_TIMEOUT_WITH_SAFE_RESULT"
    return "SHADOW_SUCCESS"


def execute_mes_v2_shadow(
    *,
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    official_result: Mapping[str, Any],
    config: Mapping[str, Any],
    baseline_solver: Callable[..., dict[str, Any]] = solve_relay_validation,
) -> dict[str, Any]:
    """Execute the sidecar without mutating or returning executable coordinates."""

    section = config.get("mes_v2_shadow")
    if not isinstance(section, Mapping) or section.get("enabled") is not True:
        return {
            "official_result": _official_summary(official_result),
            "shadow_result": None,
            "comparison_result": None,
            "shadow_status": "SHADOW_SKIPPED",
            "promotion_eligibility": False,
            "reason": "FEATURE_FLAG_DISABLED",
        }
    budget = float(section.get("time_budget_seconds", 30.0))
    audit_dir = Path(str(section.get("audit_dir", "运行审计/mes_v2_shadow")))
    try:
        required_cargo = {
            "cargo_id", "order_id", "length_cm", "width_cm", "height_cm", "weight_kg"
        }
        required_vehicle = {
            "inner_length_cm", "inner_width_cm", "inner_height_cm", "max_weight_kg",
            "available_count", "fixed_cost",
        }
        missing_cargo = sorted(required_cargo - set(cargo_df.columns))
        missing_vehicle = sorted(required_vehicle - set(vehicle_df.columns))
        if missing_cargo or missing_vehicle:
            payload = {
                "schema_version": "mes_v2_shadow_audit_v1",
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "official_result": _official_summary(official_result),
                "shadow_result": None,
                "comparison_result": None,
                "shadow_status": "SHADOW_SKIPPED",
                "promotion_eligibility": False,
                "reason": "INPUT_CONTRACT_NOT_AVAILABLE",
                "missing_cargo_fields": missing_cargo,
                "missing_vehicle_fields": missing_vehicle,
            }
            _write_audit(audit_dir, payload)
            return payload

        baseline = baseline_solver(
            cargo_df,
            vehicle_df,
            solver_mode="optimized_mes",
            total_budget_seconds=budget,
        )
        compacted = run_fleet_compaction_v2(
            cargo_df,
            vehicle_df,
            baseline_result=baseline,
            total_budget_seconds=budget,
        )
        shadow = compact_tail_vehicle_v2(
            cargo_df,
            vehicle_df,
            compacted,
            total_budget_seconds=budget,
        )
        baseline_record = build_equal_fulfillment_record(
            dataset_id="SHADOW_BATCH",
            cargo_df=cargo_df,
            vehicle_df=vehicle_df,
            result=baseline,
            algorithm_version=MES_VALIDATION_VERSION,
            rule_config=DEFAULT_RULE_CONFIG,
            time_budget_seconds=budget,
            random_seed=0,
        )
        shadow_record = build_equal_fulfillment_record(
            dataset_id="SHADOW_BATCH",
            cargo_df=cargo_df,
            vehicle_df=vehicle_df,
            result=shadow,
            algorithm_version=MES_V2_VERSION,
            rule_config=DEFAULT_RULE_CONFIG,
            time_budget_seconds=budget,
            random_seed=0,
        )
        comparison = compare_equal_fulfillment(baseline_record, shadow_record)
        payload = {
            "schema_version": "mes_v2_shadow_audit_v1",
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "input_fingerprint": canonical_frame_hash(cargo_df),
            "vehicle_pool_fingerprint": canonical_frame_hash(vehicle_df),
            "official_result": _official_summary(official_result),
            "shadow_result": _record_summary(shadow_record),
            "comparison_result": comparison,
            "shadow_status": _shadow_status(shadow, shadow_record),
            "promotion_eligibility": False,
            "promotion_reason": "DEVELOPMENT_AND_REAL_BATCH_GATES_PENDING",
            "coordinates_exported": False,
            "external_data_transfer": False,
        }
        _write_audit(audit_dir, payload)
        return payload
    except Exception as exc:
        payload = {
            "schema_version": "mes_v2_shadow_audit_v1",
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "official_result": _official_summary(official_result),
            "shadow_result": None,
            "comparison_result": None,
            "shadow_status": "SHADOW_INTERNAL_ERROR",
            "promotion_eligibility": False,
            "error_type": type(exc).__name__,
            "coordinates_exported": False,
            "external_data_transfer": False,
        }
        _write_audit(audit_dir, payload)
        return payload
