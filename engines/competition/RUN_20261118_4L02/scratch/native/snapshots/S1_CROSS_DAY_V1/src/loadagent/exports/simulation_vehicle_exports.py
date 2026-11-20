"""Per-vehicle delivery bundles bound to append-only simulation evidence."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from pathlib import Path
import shutil
from typing import Any, Mapping

from src.loadagent.application.operator_application import decision_fingerprint
from src.loadagent.domain.operational_contracts import canonical_sha256

from .delivery_exports import write_delivery_bundle


SIMULATION_VEHICLE_EXPORT_CONTRACT_VERSION = "loadagent-simulation-vehicle-export-v1"
_ASSURANCE_LABELS = (
    "RESEARCH_PROTOTYPE",
    "SIMULATION_ONLY",
    "NO_GO_PRODUCTION_AUTOMATION",
    "BLOCKED_DATA_ACCESS",
)


def _vehicle_ids(task: Mapping[str, Any], decision: Mapping[str, Any]) -> set[str]:
    candidate = task.get("candidate") or {}
    candidate_ids = {
        str(value) for value in candidate.get("vehicle_instance_ids") or () if str(value).strip()
    }
    plan_ids = {
        str(row.get("vehicle_id"))
        for row in decision.get("vehicle_plan") or ()
        if isinstance(row, Mapping) and str(row.get("vehicle_id") or "").strip()
    }
    if candidate_ids and plan_ids and candidate_ids != plan_ids:
        raise ValueError("simulation_vehicle_export_identity_mismatch")
    return candidate_ids or plan_ids


def _task_for_vehicle(
    snapshot: Mapping[str, Any], vehicle_instance_id: str
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    matches = []
    for row in snapshot.get("loading_tasks") or ():
        if not isinstance(row, Mapping) or not isinstance(row.get("task"), Mapping):
            continue
        task = dict(row["task"])
        decision = task.get("decision_package")
        if not isinstance(decision, Mapping):
            continue
        if vehicle_instance_id in _vehicle_ids(task, decision):
            matches.append((str(row.get("lane_name") or ""), task, dict(decision)))
    if not matches:
        # Completed coordinator tasks may be compacted after dispatch. The
        # full-auto dispatch fact carries the immutable decision package needed
        # for the same five-file export contract.
        for raw_dispatch in snapshot.get("dispatches") or ():
            if (
                not isinstance(raw_dispatch, Mapping)
                or str(raw_dispatch.get("vehicle_instance_id") or "") != vehicle_instance_id
                or not isinstance(raw_dispatch.get("decision_package"), Mapping)
            ):
                continue
            dispatch = dict(raw_dispatch)
            decision = dict(dispatch["decision_package"])
            if vehicle_instance_id not in _vehicle_ids({}, decision):
                raise ValueError("simulation_vehicle_export_identity_mismatch")
            matches.append(
                (
                    str(dispatch.get("lane_name") or ""),
                    {
                        "task_id": str(dispatch.get("task_id") or ""),
                        "status": "SIMULATED_DISPATCH",
                        "decision_package": decision,
                        "decision_package_sha256": str(
                            dispatch.get("decision_package_sha256") or ""
                        ),
                    },
                    decision,
                )
            )
    if not matches:
        raise ValueError("simulation_vehicle_export_task_not_found")
    if len(matches) != 1:
        raise ValueError("simulation_vehicle_export_task_ambiguous")
    return matches[0]


def _safety_passed(decision: Mapping[str, Any]) -> bool:
    blocking = {"hard_fail", "fail", "failed", "error", "not_evaluated"}
    checks = decision.get("post_check") or ()
    return bool(checks) and not any(
        str(row.get("status") or "").strip().lower() in blocking
        for row in checks
        if isinstance(row, Mapping)
    )


def _dispatch_for_vehicle(
    snapshot: Mapping[str, Any], vehicle_instance_id: str
) -> dict[str, Any] | None:
    matches = [
        dict(row)
        for row in snapshot.get("dispatches") or ()
        if isinstance(row, Mapping)
        and str(row.get("vehicle_instance_id") or "") == vehicle_instance_id
    ]
    if len(matches) > 1:
        raise ValueError("simulation_vehicle_export_dispatch_ambiguous")
    return matches[0] if matches else None


def _file_evidence(path: Path) -> dict[str, Any]:
    return {
        "sha256": sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
    }


def _remove_failed_bundle(result: Mapping[str, Any]) -> None:
    for key in ("public_dir", "audit_dir"):
        value = result.get(key)
        if value:
            shutil.rmtree(Path(str(value)), ignore_errors=True)


def _existing_export(
    facts: list[Mapping[str, Any]], vehicle_id: str, package_sha256: str
) -> dict[str, Any] | None:
    matches = [
        fact
        for fact in facts
        if fact.get("fact_type") == "EXPORT_INDEX"
        and fact.get("payload", {}).get("vehicle_instance_id") == vehicle_id
        and fact.get("payload", {}).get("decision_package_sha256") == package_sha256
    ]
    if not matches:
        return None
    if len(matches) != 1:
        raise RuntimeError("simulation_vehicle_export_index_ambiguous")
    fact = matches[0]
    payload = fact["payload"]
    paths = payload.get("public_paths") or {}
    evidence = payload.get("public_files") or {}
    if set(paths) != set(evidence) or len(paths) != 5:
        raise RuntimeError("simulation_vehicle_export_index_invalid")
    for name, raw_path in paths.items():
        path = Path(str(raw_path))
        if not path.is_file() or _file_evidence(path) != evidence[name]:
            raise RuntimeError("simulation_vehicle_export_artifact_mismatch")
    return {
        "status": "ok",
        "public_dir": str(payload["public_dir"]),
        "files": {name: str(path) for name, path in paths.items()},
        "audit_dir": str(payload.get("audit_dir") or ""),
        "export_index_fact_sha256": fact["fact_sha256"],
    }


def write_simulation_vehicle_bundle(
    *,
    snapshot: Mapping[str, Any],
    simulation_run_id: str,
    vehicle_instance_id: str,
    archive: Any,
    output_root: str | Path,
    completed_at: datetime,
    polish: Mapping[str, Any] | None = None,
    provider: Any = None,
) -> dict[str, Any]:
    """Publish one simulation vehicle bundle and append its archive index."""
    run_id = str(simulation_run_id or "").strip()
    vehicle_id = str(vehicle_instance_id or "").strip()
    if not run_id:
        raise ValueError("simulation_run_id_required")
    if not vehicle_id:
        raise ValueError("vehicle_instance_id_required")
    if completed_at.tzinfo is None or completed_at.utcoffset() is None:
        raise ValueError("completed_at_timezone_required")
    if snapshot.get("execution_scope") != "SIMULATION":
        raise ValueError("simulation_vehicle_export_scope_invalid")
    if int(snapshot.get("external_writeback_count") or 0) != 0:
        raise ValueError("simulation_vehicle_export_external_writeback_invalid")

    loaded = archive.load_run(run_id)
    snapshot_body = {key: value for key, value in snapshot.items() if key != "state_sha256"}
    if canonical_sha256(snapshot_body) != str(snapshot.get("state_sha256") or ""):
        raise ValueError("simulation_vehicle_export_snapshot_hash_mismatch")
    checkpoint = loaded.get("latest_checkpoint")
    if checkpoint is None or str(checkpoint["payload"].get("state_sha256") or "") != str(
        snapshot.get("state_sha256") or ""
    ):
        raise ValueError("simulation_vehicle_export_checkpoint_mismatch")
    lane_name, task, decision = _task_for_vehicle(snapshot, vehicle_id)
    package_sha256 = str(task.get("decision_package_sha256") or "")
    binding_sha256 = str(
        (decision.get("simulation_binding") or {}).get("decision_package_sha256") or ""
    )
    if not package_sha256 or package_sha256 != binding_sha256:
        raise ValueError("simulation_vehicle_export_package_hash_mismatch")
    existing = _existing_export(loaded["facts"], vehicle_id, package_sha256)
    if existing is not None:
        return existing

    safety_passed = _safety_passed(decision)
    dispatch = _dispatch_for_vehicle(snapshot, vehicle_id)
    task_status = str(task.get("status") or "UNKNOWN")
    final_record = task_status == "SIMULATED_DISPATCH" and safety_passed and dispatch is not None
    blocked_reasons = []
    if task_status not in {"SEALED", "SIMULATED_DISPATCH"}:
        blocked_reasons.append("VEHICLE_NOT_SEALED")
    if not safety_passed:
        blocked_reasons.append("SAFETY_POST_CHECK_NOT_PASSED")
    if dispatch is None:
        blocked_reasons.append("SIMULATED_DISPATCH_NOT_RECORDED")

    attachment = {
        "contract_version": SIMULATION_VEHICLE_EXPORT_CONTRACT_VERSION,
        "product_labels": list(_ASSURANCE_LABELS),
        "simulation_run_id": run_id,
        "plan_version_id": loaded["plan"]["plan_version_id"],
        "vehicle_instance_id": vehicle_id,
        "lane_name": lane_name,
        "task_id": str(task.get("task_id") or ""),
        "task_status": task_status,
        "artifact_status": ("FINAL_SIMULATION_RECORD" if final_record else "DRAFT_BLOCKED"),
        "blocked_reasons": blocked_reasons,
        "decision_package_sha256": package_sha256,
        "decision_fingerprint": decision_fingerprint(decision),
        "dispatch_sha256": None if dispatch is None else dispatch.get("dispatch_sha256"),
        "execution_scope": "SIMULATION",
        "external_writeback_count": 0,
        "release_allowed": False,
        "release_status": "NO_GO_PRODUCTION_AUTOMATION",
        "database_state": {
            "integrity_check": archive.integrity_check(),
            "latest_fact_sha256": loaded["latest_fact_sha256"],
            "run_record_sha256": loaded["run"]["run_record_sha256"],
            "plan_record_sha256": loaded["plan"]["plan_record_sha256"],
        },
    }
    if attachment["database_state"]["integrity_check"] != "ok":
        raise RuntimeError("simulation_archive_integrity_check_failed")

    result = write_delivery_bundle(
        decision,
        output_root,
        f"{vehicle_id}_全自动仿真",
        polish,
        provider=provider,
        completed_at=completed_at,
        report_identity={
            "task_id": str(task.get("task_id") or ""),
            "trace_id": str(decision.get("trace_id") or ""),
            "decision_fingerprint": attachment["decision_fingerprint"],
            "result_sha256": package_sha256,
            "safety_status": "PASS" if safety_passed else "BLOCKED",
            "review_eligible": safety_passed,
            "planning_gate_passed": safety_passed,
            "field_release_status": "NO_GO_PRODUCTION_AUTOMATION",
            "release_allowed": False,
        },
        audit_attachment=attachment,
    )
    if result.get("status") != "ok":
        return result

    try:
        files = {name: _file_evidence(Path(path)) for name, path in result["files"].items()}
        index_body = {
            "contract_version": SIMULATION_VEHICLE_EXPORT_CONTRACT_VERSION,
            "simulation_run_id": run_id,
            "plan_version_id": loaded["plan"]["plan_version_id"],
            "vehicle_instance_id": vehicle_id,
            "task_id": str(task.get("task_id") or ""),
            "decision_package_sha256": package_sha256,
            "audit_attachment_sha256": files["audit_attachment_json"]["sha256"],
            "public_file_count": len(files),
            "public_files": files,
            "public_dir": str(result["public_dir"]),
            "public_paths": {name: str(path) for name, path in result["files"].items()},
            "audit_dir": str(result["audit_dir"]),
            "release_allowed": False,
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }
        export_id = "EXPORT-" + canonical_sha256(index_body)[:24]
        fact = archive.append_fact(
            simulation_run_id=run_id,
            fact_type="EXPORT_INDEX",
            fact_id=export_id,
            occurred_at=completed_at,
            payload={
                **index_body,
                "export_index_payload_sha256": canonical_sha256(index_body),
            },
            idempotency_key=f"export:{vehicle_id}:{package_sha256}",
        )
    except Exception as exc:
        _remove_failed_bundle(result)
        return {
            "status": "blocked",
            "reason": f"simulation_export_index_failed:{type(exc).__name__}",
            "error_code": str(exc),
        }
    return {**result, "export_index_fact_sha256": fact["fact_sha256"]}


__all__ = [
    "SIMULATION_VEHICLE_EXPORT_CONTRACT_VERSION",
    "write_simulation_vehicle_bundle",
]
