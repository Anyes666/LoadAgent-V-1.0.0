"""Run-level delivery artifacts projected from archived simulation facts."""

from __future__ import annotations

import csv
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
from typing import Any, Iterable, Mapping
from uuid import uuid4

from src.loadagent.domain.operational_contracts import canonical_sha256


SIMULATION_RUN_EXPORT_CONTRACT_VERSION = "loadagent-simulation-run-export-v1"


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(
            dict(value),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        ),
        encoding="utf-8",
    )


def _file_evidence(path: Path) -> dict[str, Any]:
    return {
        "sha256": sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
    }


def _write_daily_metrics(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    items = [dict(row) for row in rows]
    fieldnames = [
        "date",
        "arrived_order_count",
        "arrived_vehicle_count",
        "decision_count",
        "dispatch_now_count",
        "wait_count",
        "dispatch_count",
        "dispatched_physical_cargo_count",
        "contribution_profit_p50_yuan",
        "issue_count",
        "execution_scope",
        "external_writeback_count",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(items)


def _conclusions(summary: Mapping[str, Any]) -> dict[str, Any]:
    conservation_passed = (summary.get("conservation") or {}).get("status") == "PASS"
    zero_writeback = int(summary.get("external_writeback_count") or 0) == 0
    engineering_passed = conservation_passed and zero_writeback
    return {
        "contract_version": "loadagent-simulation-dual-conclusion-v1",
        "simulation_run_id": summary.get("simulation_run_id"),
        "engineering": {
            "status": "PASS" if engineering_passed else "FAIL",
            "scope": "SIMULATION_EVIDENCE_INTEGRITY_ONLY",
            "conservation_status": (summary.get("conservation") or {}).get("status"),
            "external_writeback_count": int(summary.get("external_writeback_count") or 0),
        },
        "operations": {
            "status": (
                "SIMULATION_RESULT_AVAILABLE" if engineering_passed else "SIMULATION_RESULT_INVALID"
            ),
            "profit_status": (summary.get("operating_contribution_profit") or {}).get("status"),
            "enterprise_validation_status": "BLOCKED_DATA_ACCESS",
            "claim_boundary": "NOT_ENTERPRISE_ACTUAL_PROFIT_EVIDENCE",
        },
        "product_label": "RESEARCH_PROTOTYPE",
        "execution_scope": "SIMULATION",
        "release_status": "NO_GO_PRODUCTION_AUTOMATION",
        "production_release_allowed": False,
    }


def _existing_export(
    facts: Iterable[Mapping[str, Any]], report_sha256: str
) -> dict[str, Any] | None:
    matches = [
        fact
        for fact in facts
        if fact.get("fact_type") == "EXPORT_INDEX"
        and fact.get("payload", {}).get("export_scope") == "RUN"
        and fact.get("payload", {}).get("final_summary_report_sha256") == report_sha256
    ]
    if not matches:
        return None
    if len(matches) != 1:
        raise RuntimeError("simulation_run_export_index_ambiguous")
    fact = matches[0]
    payload = fact["payload"]
    paths = payload.get("public_paths") or {}
    evidence = payload.get("public_files") or {}
    if set(paths) != set(evidence) or len(paths) != 5:
        raise RuntimeError("simulation_run_export_index_invalid")
    for name, raw_path in paths.items():
        path = Path(str(raw_path))
        if not path.is_file() or _file_evidence(path) != evidence[name]:
            raise RuntimeError("simulation_run_export_artifact_mismatch")
    return {
        "status": "ok",
        "public_dir": str(payload["public_dir"]),
        "files": {name: str(path) for name, path in paths.items()},
        "export_index_fact_sha256": fact["fact_sha256"],
    }


def write_simulation_run_bundle(
    *,
    archive: Any,
    simulation_run_id: str,
    output_root: str | Path,
    completed_at: datetime,
) -> dict[str, Any]:
    """Publish deterministic run reports and append their export index."""
    run_id = str(simulation_run_id or "").strip()
    if not run_id:
        raise ValueError("simulation_run_id_required")
    if completed_at.tzinfo is None or completed_at.utcoffset() is None:
        raise ValueError("completed_at_timezone_required")
    if archive.integrity_check() != "ok":
        raise RuntimeError("simulation_archive_integrity_check_failed")

    loaded = archive.load_run(run_id)
    facts = loaded["facts"]
    summaries = [fact for fact in facts if fact["fact_type"] == "FINAL_SUMMARY"]
    completed = [
        fact
        for fact in facts
        if fact["fact_type"] == "RUN_STATUS" and fact["payload"].get("status") == "COMPLETED"
    ]
    if len(summaries) != 1:
        raise ValueError("simulation_run_final_summary_required")
    if len(completed) != 1:
        raise ValueError("simulation_run_completed_status_required")
    summary = summaries[0]["payload"]
    if summary.get("simulation_run_id") != run_id:
        raise ValueError("simulation_run_summary_identity_mismatch")
    existing = _existing_export(facts, str(summary["report_sha256"]))
    if existing is not None:
        return existing

    daily = [fact["payload"] for fact in facts if fact["fact_type"] == "DAILY_METRICS"]
    issues = [fact["payload"] for fact in facts if fact["fact_type"] == "ISSUE"]
    issue_ledger = {
        "contract_version": "loadagent-simulation-issue-ledger-v1",
        "simulation_run_id": run_id,
        "total_count": len(issues),
        "items": issues,
    }

    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".simulation_run_stage_", dir=root))
    timestamp = completed_at.strftime("%Y%m%d_%H%M%S")
    staged_bundle = stage / f"{run_id}_{timestamp}"
    staged_bundle.mkdir()
    destination: Path | None = None
    try:
        files = {
            "daily_metrics_csv": staged_bundle / "逐日指标.csv",
            "issue_ledger_json": staged_bundle / "问题台账.json",
            "final_summary_json": staged_bundle / "最终汇总.json",
            "engineering_operations_conclusion_json": (staged_bundle / "工程运营双结论.json"),
        }
        _write_daily_metrics(files["daily_metrics_csv"], daily)
        _write_json(files["issue_ledger_json"], issue_ledger)
        _write_json(files["final_summary_json"], summary)
        _write_json(
            files["engineering_operations_conclusion_json"],
            _conclusions(summary),
        )
        manifest = {
            "contract_version": SIMULATION_RUN_EXPORT_CONTRACT_VERSION,
            "simulation_run_id": run_id,
            "plan_version_id": loaded["plan"]["plan_version_id"],
            "generated_at": completed_at.isoformat(),
            "source_chain_head_sha256": loaded["latest_fact_sha256"],
            "run_record_sha256": loaded["run"]["run_record_sha256"],
            "plan_record_sha256": loaded["plan"]["plan_record_sha256"],
            "final_summary_report_sha256": summary["report_sha256"],
            "source_files": {name: _file_evidence(path) for name, path in files.items()},
            "product_labels": [
                "RESEARCH_PROTOTYPE",
                "SIMULATION_ONLY",
                "NO_GO_PRODUCTION_AUTOMATION",
                "BLOCKED_DATA_ACCESS",
            ],
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
            "release_status": "NO_GO_PRODUCTION_AUTOMATION",
            "production_release_allowed": False,
        }
        files["run_manifest_json"] = staged_bundle / "运行manifest.json"
        _write_json(files["run_manifest_json"], manifest)
        if len(list(staged_bundle.iterdir())) != 5:
            raise RuntimeError("simulation_run_export_file_count_invalid")

        destination = root / f"{staged_bundle.name}_{uuid4().hex[:8]}"
        shutil.move(str(staged_bundle), str(destination))
        published = {name: destination / path.name for name, path in files.items()}
        evidence = {name: _file_evidence(path) for name, path in published.items()}
        index_body = {
            "contract_version": SIMULATION_RUN_EXPORT_CONTRACT_VERSION,
            "export_scope": "RUN",
            "simulation_run_id": run_id,
            "plan_version_id": loaded["plan"]["plan_version_id"],
            "final_summary_report_sha256": summary["report_sha256"],
            "manifest_sha256": evidence["run_manifest_json"]["sha256"],
            "public_file_count": len(evidence),
            "public_files": evidence,
            "public_dir": str(destination),
            "public_paths": {name: str(path) for name, path in published.items()},
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
            "release_allowed": False,
        }
        index_hash = canonical_sha256(index_body)
        fact = archive.append_fact(
            simulation_run_id=run_id,
            fact_type="EXPORT_INDEX",
            fact_id=f"EXPORT-RUN-{index_hash[:24]}",
            occurred_at=completed_at,
            payload={
                **index_body,
                "export_index_payload_sha256": index_hash,
            },
            idempotency_key=f"run-export:{summary['report_sha256']}",
        )
        return {
            "status": "ok",
            "public_dir": str(destination),
            "files": {name: str(path) for name, path in published.items()},
            "export_index_fact_sha256": fact["fact_sha256"],
        }
    except Exception:
        if destination is not None:
            shutil.rmtree(destination, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)


__all__ = [
    "SIMULATION_RUN_EXPORT_CONTRACT_VERSION",
    "write_simulation_run_bundle",
]
