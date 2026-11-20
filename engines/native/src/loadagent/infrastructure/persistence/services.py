"""Application services that wrap the unchanged LoadAgent planning workflow."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import io
import json
import logging
from pathlib import Path
from typing import Any, Callable, Mapping

import pandas as pd

from src.loadagent.application.decision_package import _audit_hashes, build_system_failure_package
from src.loadagent.infrastructure.audit.harness_audit import (
    append_event,
    audit_policy,
    decision_event,
)
from src.loadagent.application.operator_application import (
    _daily_planner_options,
    decision_fingerprint,
    run_operator_workflow,
)
from src.loadagent.application.operator_import import normalize_operator_inputs
from src.loadagent.domain.field_safety import assess_field_release
from src.loadagent.domain.commercial_cost import compare_matched_plans
from src.loadagent.domain.shadow_trial_contract import (
    append_trial_event,
    freeze_shadow_trial as freeze_shadow_trial_contract,
    lock_candidate_for_validation,
    summarize_shadow_trial,
)

from .models import (
    ENTERPRISE_CONTRACT_VERSION,
    FIELD_MAPPING_VERSION,
    SnapshotPayload,
)
from .repository import ShadowRepository
from .safety_contract import assess_safety_contract
from src.loadagent.integrations.enterprise_gateway import (
    EndpointConfig,
    EnterpriseGateway,
    GatewayActor,
)


WorkflowRunner = Callable[..., dict[str, Any]]

_LOG = logging.getLogger("loadagent.infrastructure.persistence.services")

_ALGORITHM_SOURCE_ROOTS = (
    "src/loadagent/application",
    "src/loadagent/domain/packing",
    "src/loadagent/domain/rules",
)
_ALGORITHM_SOURCE_FILES = (
    "src/loadagent/domain/field_safety.py",
    "src/loadagent/exports/rule_risk_report.py",
    "src/loadagent/infrastructure/persistence/safety_contract.py",
)


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _read_csv(raw: bytes, filename: str) -> tuple[pd.DataFrame, str]:
    if not str(filename).lower().endswith(".csv"):
        raise ValueError("csv_required")
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("csv_encoding_unsupported")


def _frame_csv(frame: pd.DataFrame) -> bytes:
    return frame.to_csv(index=False).encode("utf-8")


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _json_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    visible = frame.astype(object).where(pd.notna(frame), None)
    return visible.to_dict("records")


class EnterpriseShadowService:
    """Use-case facade for tasks, versions, comparison, review, and replay."""

    def __init__(
        self,
        repository: ShadowRepository,
        *,
        workspace_root: str | Path,
        config_path: str | Path = "config.json",
        workflow_runner: WorkflowRunner = run_operator_workflow,
        integration_endpoints: Mapping[str, EndpointConfig] | None = None,
    ):
        self.repository = repository
        self.workspace_root = Path(workspace_root).resolve()
        candidate = Path(config_path)
        self.config_path = candidate if candidate.is_absolute() else self.workspace_root / candidate
        self.workflow_runner = workflow_runner
        self.gateway = EnterpriseGateway(
            repository,
            endpoints=integration_endpoints,
        )

    def _verified_plan_bundle(
        self,
        task_id: str,
        version_no: int,
    ) -> dict[str, dict[str, Any]]:
        """Read a plan bundle across repository versions.

        A Streamlit hot-reload can retain a repository instance created before
        ``get_verified_plan_bundle`` was added.  Keep the same immutable
        verification contract by falling back to the two public readers.
        """
        loader = getattr(self.repository, "get_verified_plan_bundle", None)
        if callable(loader):
            return loader(task_id, int(version_no))
        plan = self.repository.get_plan_version(task_id, int(version_no))
        return {
            "plan": plan,
            "cargo_snapshot": self.repository.get_snapshot("cargo", str(plan["cargo_snapshot_id"])),
            "vehicle_snapshot": self.repository.get_snapshot(
                "vehicle", str(plan["vehicle_snapshot_id"])
            ),
        }

    def _config(self) -> dict[str, Any]:
        try:
            return json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            _LOG.error("config read failed: %s: %r", self.config_path, exc)
            raise

    def _config_version(self, config: dict[str, Any]) -> str:
        sanitized = deepcopy(config)
        sanitized.pop("llm", None)
        return "sha256:" + _sha256(_canonical_json(sanitized))

    def _algorithm_version(self) -> str:
        digest = hashlib.sha256()
        relatives = set(_ALGORITHM_SOURCE_FILES)
        for source_root in _ALGORITHM_SOURCE_ROOTS:
            root = self.workspace_root / source_root
            relatives.update(
                path.relative_to(self.workspace_root).as_posix()
                for path in root.rglob("*.py")
                if path.is_file()
            )
        for relative in sorted(relatives):
            path = self.workspace_root / relative
            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
        return "frozen-production-v1+sha256:" + digest.hexdigest()

    @staticmethod
    def _snapshot_payloads(
        *,
        cargo_bytes: bytes,
        vehicle_bytes: bytes,
        cargo_name: str,
        vehicle_name: str,
        source: str,
    ) -> tuple[SnapshotPayload, SnapshotPayload, dict[str, Any]]:
        original_cargo, cargo_encoding = _read_csv(cargo_bytes, cargo_name)
        original_vehicles, vehicle_encoding = _read_csv(vehicle_bytes, vehicle_name)
        cargo, vehicles, mapping = normalize_operator_inputs(original_cargo, original_vehicles)
        cargo_normalized = _frame_csv(cargo)
        vehicle_normalized = _frame_csv(vehicles)
        shared_mapping = {
            **mapping,
            "cargo_encoding": cargo_encoding,
            "vehicle_encoding": vehicle_encoding,
        }
        return (
            SnapshotPayload(
                filename=Path(cargo_name).name,
                raw_bytes=cargo_bytes,
                raw_sha256=_sha256(cargo_bytes),
                normalized_bytes=cargo_normalized,
                normalized_sha256=_sha256(cargo_normalized),
                row_count=len(cargo),
                source=source,
                field_mapping_version=FIELD_MAPPING_VERSION,
                mapping=shared_mapping,
            ),
            SnapshotPayload(
                filename=Path(vehicle_name).name,
                raw_bytes=vehicle_bytes,
                raw_sha256=_sha256(vehicle_bytes),
                normalized_bytes=vehicle_normalized,
                normalized_sha256=_sha256(vehicle_normalized),
                row_count=len(vehicles),
                source=source,
                field_mapping_version=FIELD_MAPPING_VERSION,
                mapping=shared_mapping,
            ),
            {
                "cargo": cargo,
                "vehicles": vehicles,
                "mapping": shared_mapping,
            },
        )

    @staticmethod
    def _metrics(
        decision: dict[str, Any],
        cargo: pd.DataFrame,
    ) -> dict[str, Any]:
        placements = [item for item in decision.get("result_df") or [] if isinstance(item, dict)]
        unplaced = [item for item in decision.get("unplaced_df") or [] if isinstance(item, dict)]
        vehicles = {
            str(item.get("vehicle_id")) for item in placements if item.get("vehicle_id") is not None
        }
        engine_metrics = decision.get("metrics")
        engine_metrics = engine_metrics if isinstance(engine_metrics, dict) else {}
        risks = decision.get("risk_summary")
        risks = risks if isinstance(risks, dict) else {}
        return {
            "total_cargo_count": int(len(cargo)),
            "placed_count": len(placements),
            "unplaced_count": len(unplaced),
            "vehicle_count": len(vehicles),
            "volume_utilization": float(
                engine_metrics.get(
                    "volume_utilization",
                    engine_metrics.get("aggregate_volume_utilization", 0),
                )
                or 0
            ),
            "weight_utilization": float(
                engine_metrics.get(
                    "weight_utilization",
                    engine_metrics.get("aggregate_weight_utilization", 0),
                )
                or 0
            ),
            "elapsed_seconds": float(decision.get("elapsed", 0) or 0),
            "hard_fail_count": int(risks.get("hard_fail_count", 0) or 0),
            "warning_count": int(risks.get("warning_count", 0) or 0),
        }

    def create_task_and_plan(
        self,
        *,
        operator: str,
        cargo_bytes: bytes,
        vehicle_bytes: bytes,
        cargo_name: str = "cargo.csv",
        vehicle_name: str = "vehicle.csv",
        source_type: str = "SHADOW",
        reason: str = "ALGORITHM_GENERATED",
        assumptions_confirmed: bool = False,
    ) -> dict[str, Any]:
        cargo_snapshot, vehicle_snapshot, normalized = self._snapshot_payloads(
            cargo_bytes=cargo_bytes,
            vehicle_bytes=vehicle_bytes,
            cargo_name=cargo_name,
            vehicle_name=vehicle_name,
            source=source_type,
        )
        config = _daily_planner_options(self._config())
        algorithm_version = self._algorithm_version()
        config_version = self._config_version(config)
        created = self.repository.create_task(
            operator=operator,
            source_type=source_type,
            cargo=cargo_snapshot,
            vehicles=vehicle_snapshot,
            algorithm_version=algorithm_version,
            config_version=config_version,
        )
        try:
            return self._calculate_and_store(
                task_id=created.task_id,
                operator=operator,
                reason=reason,
                cargo_snapshot_id=created.cargo_snapshot_id,
                vehicle_snapshot_id=created.vehicle_snapshot_id,
                cargo_bytes=cargo_bytes,
                vehicle_bytes=vehicle_bytes,
                cargo_name=cargo_name,
                vehicle_name=vehicle_name,
                cargo=normalized["cargo"],
                vehicles=normalized["vehicles"],
                config=config,
                algorithm_version=algorithm_version,
                config_version=config_version,
                assumptions_confirmed=assumptions_confirmed,
                expected_parent_version_no=None,
            )
        except Exception as exc:
            # Visible-failure record stays intentionally payload-free in the DB;
            # the full error context (message + stack) is captured here so the
            # failure is reproducible from logs.
            _LOG.error(
                "plan task failed: task_id=%s operator=%s error_code=%s reason=%s",
                created.task_id,
                operator,
                type(exc).__name__,
                reason,
                exc_info=True,
            )
            self.repository.mark_task_failed(
                created.task_id,
                operator=operator,
                error_code=type(exc).__name__,
            )
            raise

    def replan(
        self,
        task_id: str,
        *,
        operator: str,
        reason: str,
        cargo_bytes: bytes,
        vehicle_bytes: bytes,
        cargo_name: str = "cargo.csv",
        vehicle_name: str = "vehicle.csv",
        assumptions_confirmed: bool = False,
    ) -> dict[str, Any]:
        reason = str(reason).strip()
        if not reason:
            raise ValueError("replan_reason_required")
        expected_parent_version_no = self.repository.get_task(task_id)["active_plan_version"]
        cargo_snapshot, vehicle_snapshot, normalized = self._snapshot_payloads(
            cargo_bytes=cargo_bytes,
            vehicle_bytes=vehicle_bytes,
            cargo_name=cargo_name,
            vehicle_name=vehicle_name,
            source="REVISION",
        )
        cargo_id, vehicle_id = self.repository.add_snapshots(
            task_id,
            cargo=cargo_snapshot,
            vehicles=vehicle_snapshot,
            operator=operator,
            reason=reason,
        )
        config = _daily_planner_options(self._config())
        try:
            return self._calculate_and_store(
                task_id=task_id,
                operator=operator,
                reason=reason,
                cargo_snapshot_id=cargo_id,
                vehicle_snapshot_id=vehicle_id,
                cargo_bytes=cargo_bytes,
                vehicle_bytes=vehicle_bytes,
                cargo_name=cargo_name,
                vehicle_name=vehicle_name,
                cargo=normalized["cargo"],
                vehicles=normalized["vehicles"],
                config=config,
                algorithm_version=self._algorithm_version(),
                config_version=self._config_version(config),
                assumptions_confirmed=assumptions_confirmed,
                expected_parent_version_no=expected_parent_version_no,
            )
        except Exception as exc:
            self.repository.mark_task_failed(
                task_id,
                operator=operator,
                error_code=type(exc).__name__,
            )
            raise

    def replan_from_version(
        self,
        task_id: str,
        version_no: int,
        *,
        operator: str,
        reason: str,
        assumptions_confirmed: bool = False,
    ) -> dict[str, Any]:
        """Recompute a stored version from its verified raw input snapshots."""
        bundle = self._verified_plan_bundle(task_id, int(version_no))
        cargo_snapshot = bundle["cargo_snapshot"]
        vehicle_snapshot = bundle["vehicle_snapshot"]
        return self.replan(
            task_id,
            operator=operator,
            reason=reason,
            cargo_bytes=bytes(cargo_snapshot["raw_blob"]),
            vehicle_bytes=bytes(vehicle_snapshot["raw_blob"]),
            cargo_name=str(cargo_snapshot["filename"]),
            vehicle_name=str(vehicle_snapshot["filename"]),
            assumptions_confirmed=assumptions_confirmed,
        )

    def _calculate_and_store(
        self,
        *,
        task_id: str,
        operator: str,
        reason: str,
        cargo_snapshot_id: str,
        vehicle_snapshot_id: str,
        cargo_bytes: bytes,
        vehicle_bytes: bytes,
        cargo_name: str,
        vehicle_name: str,
        cargo: pd.DataFrame,
        vehicles: pd.DataFrame,
        config: dict[str, Any],
        algorithm_version: str,
        config_version: str,
        assumptions_confirmed: bool,
        expected_parent_version_no: int | None,
    ) -> dict[str, Any]:
        response = self.workflow_runner(
            cargo_bytes,
            vehicle_bytes,
            cargo_name,
            vehicle_name,
            config=config,
            audience="dispatcher",
            provider=None,
            assumptions_confirmed=assumptions_confirmed,
        )
        decision = response.get("decision")
        if not isinstance(decision, dict):
            raise RuntimeError("workflow_decision_missing")
        return self._store_decision(
            task_id=task_id,
            operator=operator,
            reason=reason,
            cargo_snapshot_id=cargo_snapshot_id,
            vehicle_snapshot_id=vehicle_snapshot_id,
            cargo_bytes=cargo_bytes,
            cargo=cargo,
            vehicles=vehicles,
            config=config,
            algorithm_version=algorithm_version,
            config_version=config_version,
            decision=decision,
            expected_parent_version_no=expected_parent_version_no,
        )

    def persist_workflow_result(
        self,
        *,
        operator: str,
        cargo_bytes: bytes,
        vehicle_bytes: bytes,
        cargo_name: str,
        vehicle_name: str,
        workflow_result: dict[str, Any],
        task_id: str | None = None,
        reason: str = "OPERATOR_CALCULATION",
        source_type: str = "OPERATOR",
        compatibility_audit: dict[str, Any] | None = None,
        effective_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist an already computed workflow without executing Planner again."""
        decision = workflow_result.get("decision")
        if not isinstance(decision, dict):
            raise RuntimeError("workflow_decision_missing")
        cargo_snapshot, vehicle_snapshot, normalized = self._snapshot_payloads(
            cargo_bytes=cargo_bytes,
            vehicle_bytes=vehicle_bytes,
            cargo_name=cargo_name,
            vehicle_name=vehicle_name,
            source=source_type if task_id is None else "REVISION",
        )
        if effective_config is not None:
            config = deepcopy(effective_config)
        else:
            recorded_config = (decision.get("audit") or {}).get("sanitized_config")
            config = (
                deepcopy(recorded_config) if isinstance(recorded_config, dict) else self._config()
            )
        algorithm_version = self._algorithm_version()
        config_version = self._config_version(config)
        if task_id is None:
            created = self.repository.create_task(
                operator=operator,
                source_type=source_type,
                cargo=cargo_snapshot,
                vehicles=vehicle_snapshot,
                algorithm_version=algorithm_version,
                config_version=config_version,
            )
            persisted_task_id = created.task_id
            cargo_snapshot_id = created.cargo_snapshot_id
            vehicle_snapshot_id = created.vehicle_snapshot_id
            expected_parent_version_no = None
        else:
            persisted_task_id = str(task_id)
            expected_parent_version_no = self.repository.get_task(persisted_task_id)[
                "active_plan_version"
            ]
            cargo_snapshot_id, vehicle_snapshot_id = self.repository.add_snapshots(
                persisted_task_id,
                cargo=cargo_snapshot,
                vehicles=vehicle_snapshot,
                operator=operator,
                reason=reason,
            )
        try:
            return self._store_decision(
                task_id=persisted_task_id,
                operator=operator,
                reason=reason,
                cargo_snapshot_id=cargo_snapshot_id,
                vehicle_snapshot_id=vehicle_snapshot_id,
                cargo_bytes=cargo_bytes,
                cargo=normalized["cargo"],
                vehicles=normalized["vehicles"],
                config=config,
                algorithm_version=algorithm_version,
                config_version=config_version,
                decision=decision,
                compatibility_audit=compatibility_audit,
                expected_parent_version_no=expected_parent_version_no,
            )
        except Exception as exc:
            self.repository.mark_task_failed(
                persisted_task_id,
                operator=operator,
                error_code=type(exc).__name__,
            )
            raise

    def build_bound_system_failure(
        self,
        errors: list[dict[str, Any]],
        *,
        cargo_bytes: bytes,
        vehicle_bytes: bytes,
        cargo_name: str,
        vehicle_name: str,
        effective_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build a failure package bound to the exact normalized inputs/config."""
        _, _, normalized = self._snapshot_payloads(
            cargo_bytes=cargo_bytes,
            vehicle_bytes=vehicle_bytes,
            cargo_name=cargo_name,
            vehicle_name=vehicle_name,
            source="SYSTEM_FAILURE",
        )
        config = deepcopy(effective_config) if effective_config is not None else self._config()
        return build_system_failure_package(
            errors,
            cargo_df=normalized["cargo"],
            vehicle_df=normalized["vehicles"],
            config=config,
        )

    def _store_decision(
        self,
        *,
        task_id: str,
        operator: str,
        reason: str,
        cargo_snapshot_id: str,
        vehicle_snapshot_id: str,
        cargo_bytes: bytes,
        cargo: pd.DataFrame,
        vehicles: pd.DataFrame,
        config: dict[str, Any],
        algorithm_version: str,
        config_version: str,
        decision: dict[str, Any],
        compatibility_audit: dict[str, Any] | None = None,
        expected_parent_version_no: int | None = None,
    ) -> dict[str, Any]:
        expected_input_hash, expected_config_hash, _ = _audit_hashes(
            cargo,
            vehicles,
            config,
        )
        if str(decision.get("status") or "") == "system_failure" and (
            decision.get("input_hash") != expected_input_hash
            or decision.get("config_hash") != expected_config_hash
        ):
            decision = build_system_failure_package(
                decision.get("errors") or [],
                cargo_df=cargo,
                vehicle_df=vehicles,
                config=config,
                elapsed=float(decision.get("elapsed") or 0.0),
            )
        for field, expected in (
            ("input_hash", expected_input_hash),
            ("config_hash", expected_config_hash),
        ):
            actual = str(decision.get(field) or "")
            if actual != expected:
                raise ValueError(f"decision_{field}_mismatch")

        expected_cargo_ids = [str(value) for value in cargo["cargo_id"].tolist()]
        observed_cargo_ids = [
            str(item.get("cargo_id"))
            for section in ("result_df", "unplaced_df")
            for item in (decision.get(section) or [])
            if isinstance(item, dict) and item.get("cargo_id") is not None
        ]
        if (
            len(observed_cargo_ids) != len(expected_cargo_ids)
            or len(set(observed_cargo_ids)) != len(observed_cargo_ids)
            or set(observed_cargo_ids) != set(expected_cargo_ids)
        ):
            raise ValueError("decision_cargo_identity_mismatch")

        available_vehicle_ids = {str(value) for value in vehicles["vehicle_id"].tolist()}
        referenced_vehicle_ids = {
            str(item.get("vehicle_id"))
            for section in ("result_df", "vehicle_plan")
            for item in (decision.get(section) or [])
            if isinstance(item, dict) and item.get("vehicle_id") is not None
        }
        if not referenced_vehicle_ids.issubset(available_vehicle_ids):
            raise ValueError("decision_vehicle_identity_mismatch")

        if compatibility_audit is None:
            compatibility_audit = append_event(
                audit_policy(config, self.workspace_root),
                decision_event(
                    decision,
                    decision_fingerprint(decision),
                    elapsed_seconds=decision.get("elapsed"),
                ),
            ).to_dict()
        safety = assess_safety_contract(cargo_bytes, decision)
        metrics = self._metrics(decision, cargo)
        metrics["unknown_count"] = sum(
            item.get("status") == "UNKNOWN" for item in safety.get("issues") or []
        ) + sum(
            item.get("enterprise_status") == "UNKNOWN" for item in safety.get("rule_statuses") or []
        )
        task = self.repository.get_task(task_id)
        planning_gate_passed = bool(safety["release_allowed"] and compatibility_audit["ok"])
        eligible_for_review = bool(safety["eligible_for_review"] and compatibility_audit["ok"])
        release_reasons = []
        if not safety["release_allowed"]:
            release_reasons.append("enterprise_safety_" + str(safety["status"]).lower())
        if not compatibility_audit["ok"]:
            release_reasons.append("compatibility_audit_write_failed")
        if planning_gate_passed:
            release_reasons.append("field_release_authorization_required")
        envelope = {
            "contract_version": ENTERPRISE_CONTRACT_VERSION,
            "task_id": task_id,
            "version_no": None,
            "engine_decision": decision,
            "input_provenance": {
                "cargo_snapshot_id": cargo_snapshot_id,
                "vehicle_snapshot_id": vehicle_snapshot_id,
                "initial_input_snapshot_hash": task["input_snapshot_hash"],
                "algorithm_version": algorithm_version,
                "config_version": config_version,
                "compatibility_audit": compatibility_audit,
                "engine_decision_fingerprint": decision_fingerprint(decision),
            },
            "safety_contract": safety,
            "release_gate": {
                "allowed": False,
                "planning_gate_passed": planning_gate_passed,
                "field_release_required": True,
                "eligible_for_review": eligible_for_review,
                "reasons": release_reasons,
            },
            "metrics": metrics,
        }
        return self.repository.add_plan_version(
            task_id=task_id,
            cargo_snapshot_id=cargo_snapshot_id,
            vehicle_snapshot_id=vehicle_snapshot_id,
            operator=operator,
            reason=reason,
            decision_status=str(decision.get("status") or "unknown"),
            safety_status=str(safety["status"]),
            release_allowed=planning_gate_passed,
            engine_decision=decision,
            envelope=envelope,
            metrics=metrics,
            algorithm_version=algorithm_version,
            config_version=config_version,
            expected_parent_version_no=expected_parent_version_no,
        )

    def report_identity(
        self,
        task_id: str,
        version_no: int,
    ) -> dict[str, Any]:
        plan = self.repository.get_plan_version(task_id, version_no)
        decision = plan["engine_decision"]
        field_release = plan["field_release"]
        release_gate = plan["envelope"].get("release_gate") or {}
        current_config = self._config()
        algorithm_current = str(plan["algorithm_version"]) == self._algorithm_version()
        current_config_versions = {
            self._config_version(current_config),
            self._config_version(_daily_planner_options(current_config)),
        }
        config_current = str(plan["config_version"]) in current_config_versions
        return {
            "task_id": task_id,
            "version_no": int(version_no),
            "trace_id": str(decision.get("trace_id") or ""),
            "decision_fingerprint": decision_fingerprint(decision),
            "result_sha256": str(plan["result_sha256"]),
            "safety_status": str(plan["safety_status"]),
            "planning_gate_passed": bool(plan["planning_release_allowed"]),
            "review_eligible": bool(release_gate.get("eligible_for_review")),
            "field_release_status": str(field_release["status"]),
            "field_release_authorization_id": field_release["authorization_id"],
            "field_release_authorization_sha256": field_release["authorization_sha256"],
            "release_allowed": bool(plan["release_allowed"]),
            "algorithm_current": algorithm_current,
            "config_current": config_current,
            "recompute_required": not (algorithm_current and config_current),
        }

    def submit_field_release_evidence(
        self,
        task_id: str,
        version_no: int,
        *,
        operator: str,
        evidence: dict[str, Any],
    ) -> dict[str, Any]:
        plan = self.repository.get_plan_version(task_id, version_no)
        planning_safety_status = (
            str(plan["safety_status"]) if plan["planning_release_allowed"] else "BLOCK"
        )
        assessment = assess_field_release(
            evidence,
            plan_fingerprint=str(plan["result_sha256"]),
            engine_decision=plan["engine_decision"],
            planning_safety_status=planning_safety_status,
        )
        return self.repository.add_field_release_authorization(
            task_id=task_id,
            version_no=int(version_no),
            operator=operator,
            evidence=dict(evidence),
            assessment=assessment,
        )

    def field_release_evidence_template(
        self,
        task_id: str,
        version_no: int,
    ) -> dict[str, Any]:
        bundle = self._verified_plan_bundle(
            task_id,
            int(version_no),
        )
        plan = bundle["plan"]
        cargo = pd.read_csv(io.BytesIO(bundle["cargo_snapshot"]["normalized_blob"]))
        planned_weight = pd.to_numeric(
            cargo.get("weight_kg", pd.Series(dtype=float)),
            errors="coerce",
        ).sum(min_count=1)
        planned_weight_value = float(planned_weight) if pd.notna(planned_weight) else None
        pending_evidence = {"status": "PENDING", "evidence_sha256": ""}
        return {
            "plan_fingerprint": str(plan["result_sha256"]),
            "measured_dimensions": {
                **pending_evidence,
                "planned_piece_count": int(len(cargo)),
                "measured_piece_count": None,
                "max_dimension_deviation_ratio": None,
                "tolerance_ratio": None,
            },
            "weighbridge": {
                **pending_evidence,
                "gross_weight_kg": None,
                "tare_weight_kg": None,
                "net_weight_kg": None,
                "planned_weight_kg": planned_weight_value,
                "tolerance_kg": None,
            },
            "axle_loads": {**pending_evidence, "axles": []},
            "center_of_gravity": {
                **pending_evidence,
                "x_m": None,
                "y_m": None,
                "z_m": None,
                "allowed_bounds": {
                    "x_min_m": None,
                    "x_max_m": None,
                    "y_min_m": None,
                    "y_max_m": None,
                    "z_min_m": None,
                    "z_max_m": None,
                },
            },
            "lashing": {
                **pending_evidence,
                "required_points": None,
                "verified_points": None,
            },
            "packaging_compression": {
                **pending_evidence,
                "planned_piece_count": int(len(cargo)),
                "assessed_piece_count": None,
            },
            "hazardous_goods": dict(pending_evidence),
            "liquid_cargo": dict(pending_evidence),
            "irregular_cargo": dict(pending_evidence),
            "signature": None,
        }

    def record_commercial_comparison(
        self,
        task_id: str,
        version_no: int,
        *,
        operator: str,
        system_plan: dict[str, Any],
        human_plan: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist a matched cost result against immutable input snapshots."""
        bundle = self._verified_plan_bundle(
            task_id,
            int(version_no),
        )
        cargo_hashes = {
            str(bundle["cargo_snapshot"][key]).upper()
            for key in ("raw_sha256", "normalized_sha256")
        }
        vehicle_hashes = {
            str(bundle["vehicle_snapshot"][key]).upper()
            for key in ("raw_sha256", "normalized_sha256")
        }
        comparison = compare_matched_plans(system_plan, human_plan)
        binding_issues = []
        for role, plan in (("system_plan", system_plan), ("human_plan", human_plan)):
            if str(plan.get("cargo_sha256") or "").upper() not in cargo_hashes:
                binding_issues.append(
                    {
                        "code": "CARGO_SNAPSHOT_MISMATCH",
                        "path": f"{role}.cargo_sha256",
                    }
                )
            if str(plan.get("vehicle_pool_sha256") or "").upper() not in vehicle_hashes:
                binding_issues.append(
                    {
                        "code": "VEHICLE_SNAPSHOT_MISMATCH",
                        "path": f"{role}.vehicle_pool_sha256",
                    }
                )
        if binding_issues:
            comparison = {
                **comparison,
                "status": "BLOCKED_UNMATCHED_INPUT_SNAPSHOT",
                "commercial_profit_proven": False,
                "issues": [
                    *(comparison.get("issues") or []),
                    *binding_issues,
                ],
            }
        comparison["task_id"] = str(task_id)
        comparison["plan_version_no"] = int(version_no)
        comparison["input_snapshot_binding"] = {
            "cargo_snapshot_id": bundle["cargo_snapshot"]["snapshot_id"],
            "vehicle_snapshot_id": bundle["vehicle_snapshot"]["snapshot_id"],
            "cargo_hashes": sorted(cargo_hashes),
            "vehicle_hashes": sorted(vehicle_hashes),
        }
        return self.repository.add_commercial_comparison(
            task_id=task_id,
            version_no=int(version_no),
            operator=operator,
            comparison=comparison,
        )

    def freeze_shadow_trial(
        self,
        batches: list[dict[str, Any]],
        *,
        dataset_version: str,
        hypotheses: list[dict[str, Any]],
        operator: str,
    ) -> dict[str, Any]:
        manifest = freeze_shadow_trial_contract(
            batches,
            dataset_version=dataset_version,
            hypotheses=hypotheses,
        )
        stored = self.repository.create_shadow_trial_manifest(
            manifest,
            operator=operator,
        )
        return {**stored, "manifest": manifest}

    def lock_shadow_trial_candidate(
        self,
        trial_id: str,
        *,
        operator: str,
        algorithm_sha256: str,
        config_sha256: str,
        development_evidence_sha256: str,
    ) -> dict[str, Any]:
        latest = self.repository.get_latest_shadow_trial_manifest(trial_id)
        events = [value["event"] for value in self.repository.list_shadow_trial_events(trial_id)]
        locked = lock_candidate_for_validation(
            latest["manifest"],
            events,
            algorithm_sha256=algorithm_sha256,
            config_sha256=config_sha256,
            development_evidence_sha256=development_evidence_sha256,
        )
        return self.repository.append_shadow_trial_manifest_revision(
            trial_id,
            locked,
            operator=operator,
        )

    def append_shadow_trial_event(
        self,
        trial_id: str,
        event: dict[str, Any],
        *,
        operator: str,
    ) -> dict[str, Any]:
        latest = self.repository.get_latest_shadow_trial_manifest(trial_id)
        existing = [value["event"] for value in self.repository.list_shadow_trial_events(trial_id)]
        enriched = append_trial_event(
            latest["manifest"],
            existing,
            event,
        )
        return self.repository.append_shadow_trial_event(
            trial_id,
            enriched,
            operator=operator,
            manifest_revision=int(latest["revision_no"]),
        )

    def shadow_trial_summary(self, trial_id: str) -> dict[str, Any]:
        latest = self.repository.get_latest_shadow_trial_manifest(trial_id)
        events = [value["event"] for value in self.repository.list_shadow_trial_events(trial_id)]
        return summarize_shadow_trial(latest["manifest"], events)

    def export_plan_artifacts(
        self,
        task_id: str,
        version_no: int,
    ) -> dict[str, dict[str, Any]]:
        """Export traceable enterprise artifacts; never emit an unmarked plan."""
        plan = self.repository.get_plan_version(task_id, version_no)
        prefix = f"{task_id}_V{int(version_no)}"
        field_release_history = self.repository.list_field_release_authorizations(
            task_id,
            int(version_no),
        )
        field_release = plan["field_release"]
        enterprise_payload = deepcopy(plan["envelope"])
        release_gate = dict(enterprise_payload.get("release_gate") or {})
        release_reasons = [
            str(reason)
            for reason in release_gate.get("reasons") or []
            if str(reason) != "field_release_authorization_required"
        ]
        if not field_release["release_allowed"]:
            release_reasons.append("field_release_" + str(field_release["status"]).lower())
        release_gate.update(
            {
                "allowed": bool(field_release["release_allowed"]),
                "planning_gate_passed": bool(plan["planning_release_allowed"]),
                "field_release_required": True,
                "reasons": release_reasons,
            }
        )
        enterprise_payload["release_gate"] = release_gate
        enterprise_payload["field_release"] = field_release
        enterprise_payload["source_plan_result_sha256"] = str(plan["result_sha256"])
        metric_rows = [
            {"metric": key, "value": value} for key, value in sorted(plan["metrics"].items())
        ]
        return {
            "enterprise_plan": {
                "filename": f"{prefix}_enterprise_plan.json",
                "mime": "application/json",
                "data": json.dumps(
                    enterprise_payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                    allow_nan=False,
                ).encode("utf-8"),
            },
            "metrics": {
                "filename": f"{prefix}_metrics.csv",
                "mime": "text/csv",
                "data": pd.DataFrame(metric_rows).to_csv(index=False).encode("utf-8-sig"),
            },
            "field_release": {
                "filename": f"{prefix}_field_release.json",
                "mime": "application/json",
                "data": json.dumps(
                    {
                        "task_id": task_id,
                        "version_no": int(version_no),
                        "plan_result_sha256": str(plan["result_sha256"]),
                        "effective_release": field_release,
                        "authorization_history": field_release_history,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                    allow_nan=False,
                ).encode("utf-8"),
            },
        }

    def compare_versions(
        self, task_id: str, left_version: int, right_version: int
    ) -> dict[str, Any]:
        left = self.repository.get_plan_version(task_id, left_version)
        right = self.repository.get_plan_version(task_id, right_version)
        left_metrics = left["metrics"]
        right_metrics = right["metrics"]
        metric_deltas = {}
        for key in sorted(set(left_metrics) | set(right_metrics)):
            before, after = left_metrics.get(key), right_metrics.get(key)
            if isinstance(before, (int, float)) and isinstance(after, (int, float)):
                metric_deltas[key] = after - before

        def cargo_map(plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
            decision = plan["engine_decision"]
            values: dict[str, dict[str, Any]] = {}
            for state, rows in (
                ("placed", decision.get("result_df") or []),
                ("unplaced", decision.get("unplaced_df") or []),
            ):
                for item in rows:
                    if isinstance(item, dict) and item.get("cargo_id") is not None:
                        values[str(item["cargo_id"])] = {
                            "state": state,
                            "vehicle_id": item.get("vehicle_id"),
                            "x": item.get("x"),
                            "y": item.get("y"),
                            "z": item.get("z"),
                            "orientation": item.get("orientation"),
                        }
            return values

        left_cargo, right_cargo = cargo_map(left), cargo_map(right)
        cargo_changes = [
            {
                "cargo_id": cargo_id,
                "before": left_cargo.get(cargo_id),
                "after": right_cargo.get(cargo_id),
            }
            for cargo_id in sorted(set(left_cargo) | set(right_cargo))
            if left_cargo.get(cargo_id) != right_cargo.get(cargo_id)
        ]

        def risks(plan: dict[str, Any]) -> dict[str, str]:
            return {
                str(item.get("rule_id")): str(item.get("status"))
                for item in plan["engine_decision"].get("rule_risk_report") or []
                if isinstance(item, dict)
            }

        left_risk, right_risk = risks(left), risks(right)
        risk_changes = [
            {
                "rule_id": rule_id,
                "before": left_risk.get(rule_id),
                "after": right_risk.get(rule_id),
            }
            for rule_id in sorted(set(left_risk) | set(right_risk))
            if left_risk.get(rule_id) != right_risk.get(rule_id)
        ]
        return {
            "task_id": task_id,
            "left_version": int(left_version),
            "right_version": int(right_version),
            "metric_deltas": metric_deltas,
            "cargo_changes": cargo_changes,
            "risk_changes": risk_changes,
            "hash_changes": {
                "result_changed": left["result_sha256"] != right["result_sha256"],
                "algorithm_changed": left["algorithm_version"] != right["algorithm_version"],
                "config_changed": left["config_version"] != right["config_version"],
                "cargo_snapshot_changed": left["cargo_snapshot_id"] != right["cargo_snapshot_id"],
                "vehicle_snapshot_changed": left["vehicle_snapshot_id"]
                != right["vehicle_snapshot_id"],
            },
        }

    def task_detail(self, task_id: str) -> dict[str, Any]:
        return {
            "task": self.repository.get_task(task_id),
            "versions": self.repository.list_plan_versions(task_id),
            "audit_logs": self.repository.list_audit_logs(task_id),
        }

    def integration_health(self, *, actor_id: str, role: str) -> dict[str, Any]:
        return self.gateway.health_check(actor=GatewayActor(actor_id, role))

    def ingest_order_event(
        self,
        payload: Mapping[str, Any],
        *,
        source_system: str,
        idempotency_key: str,
        actor_id: str,
        role: str,
    ) -> dict[str, Any]:
        return self.gateway.ingest_order(
            payload,
            source_system=source_system,
            idempotency_key=idempotency_key,
            actor=GatewayActor(actor_id, role),
        )

    def ingest_vehicle_event(
        self,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str,
        actor_id: str,
        role: str,
    ) -> dict[str, Any]:
        return self.gateway.ingest_vehicle(
            payload,
            idempotency_key=idempotency_key,
            actor=GatewayActor(actor_id, role),
        )

    def writeback_plan_status(
        self,
        task_id: str,
        version_no: int,
        *,
        target_system: str,
        idempotency_key: str,
        actor_id: str,
        role: str,
    ) -> dict[str, Any]:
        return self.gateway.writeback_plan_status(
            task_id,
            version_no,
            target_system=target_system,
            idempotency_key=idempotency_key,
            actor=GatewayActor(actor_id, role),
        )

    def request_manual_takeover(
        self,
        task_id: str,
        version_no: int,
        *,
        reason: str,
        idempotency_key: str,
        actor_id: str,
        role: str,
    ) -> dict[str, Any]:
        return self.gateway.request_manual_takeover(
            task_id,
            version_no,
            reason=reason,
            idempotency_key=idempotency_key,
            actor=GatewayActor(actor_id, role),
        )
