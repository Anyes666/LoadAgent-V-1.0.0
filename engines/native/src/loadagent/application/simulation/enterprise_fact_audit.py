"""Read-only, complete source-to-archive reconciliation; never infers field operations."""

from collections import Counter
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from src.loadagent.application.realtime.calendar_plan import timestamp
from src.loadagent.infrastructure.persistence.enterprise_simulation import readonly
from .enterprise_simulation import identity, validate
from .enterprise_simulation_replay import EnterpriseReplayReader
from .precompute_enterprise import load_reference, MANIFEST_PATH


def audit_archive(
    directory, reference_path, *, manifest_path=MANIFEST_PATH, expected_input_fingerprint=None
):
    """Return a summary and one reconciliation record for every source-key union.

    A matching private reference is evidence for this bounded chain only. Original
    workbooks and unresolved historical hash changes remain explicitly unverified.
    """
    directory = Path(directory)
    report = {
        "schema": "loadagent-enterprise-fact-audit-v1",
        "date": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "mode": "READ_ONLY_PRIVATE_REFERENCE_TO_SAVED_SIMULATION",
        "status": "FAIL",
        "errors": [],
        "summary": {},
        "original_workbooks": "NOT_RECHECKED",
        "physical_execution_allowed": False,
    }
    checks = []

    def error(code, detail):
        report["errors"].append({"code": code, "detail": str(detail)})

    try:
        plan = json.loads((directory / "input-plan.json").read_text("utf-8"))
        rows, _ = validate(plan, plan["start"], plan["end"])
        report["identity"] = {
            "input_fingerprint": identity(plan),
            "reference_sha256": plan["reference_sha256"],
            "rows_sha256": plan["rows_sha256"],
            "start": plan["start"],
            "end": plan["end"],
            "historical_start": plan["historical_start"],
            "profile": plan["profile"],
        }
        if expected_input_fingerprint and identity(plan) != expected_input_fingerprint:
            error("TASK_INPUT_IDENTITY_MISMATCH", "任务输入指纹与归档计划不一致")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        error("INPUT_INVALID_OR_UNSUPPORTED", exc)
        return report, checks

    try:
        reader = EnterpriseReplayReader(directory)
        report["identity"].update(
            run_id=reader.manifest["run_id"],
            archive_files=reader.manifest["files"],
            manifest_sha256=sha256((directory / "manifest.json").read_bytes()).hexdigest(),
        )
        report["archive_validation"] = "PASS_FULL_SAVED_PREFIX_VALIDATION"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        error("ARCHIVE_INVALID", exc)
        report["archive_validation"] = "FAIL"

    try:
        reference_raw = Path(reference_path).read_bytes()
        reference_manifest = json.loads(Path(manifest_path).read_text("utf-8"))
        if sha256(reference_raw).hexdigest() != reference_manifest.get("reference_sha256"):
            error("REFERENCE_HASH_MISMATCH", "私有参考文件哈希与登记不一致")
            return report, checks
        reference, reference_manifest = load_reference(reference_path, manifest_path=manifest_path)
    except OSError as exc:
        error("REFERENCE_UNAVAILABLE", type(exc).__name__)
        report["status"] = "BLOCKED_REFERENCE"
        return report, checks
    except (ValueError, KeyError, TypeError) as exc:
        error("REFERENCE_INVALID", exc)
        return report, checks

    report["source_boundary"] = {
        "quantity_meaning": reference_manifest.get("quantity_meaning", "UNVERIFIED"),
        "route_basis": reference_manifest.get("route_basis", "UNVERIFIED"),
        "facts_sha256": reference_manifest.get("facts_sha256"),
        "previous_facts_sha256": reference_manifest.get("previous_facts_sha256"),
        "historical_hash_change": reference_manifest.get("facts_byte_change_reason", "UNVERIFIED"),
        "reference_sha256": reference_manifest["reference_sha256"],
        "input_time": "SHIFTED_REFERENCE_TIME_NOT_FIELD_EXECUTION_TIME",
        "carton_mapping": "MODEL_ASSUMPTION_ONE_PHYSICAL_ITEM_TO_ONE_SIMULATED_CARTON",
    }
    if reference_manifest.get("quantity_meaning") != "PHYSICAL_ITEM_COUNT_NOT_HANDLING_UNITS":
        error(
            "SOURCE_QUANTITY_MEANING_UNVERIFIED", "来源未确认物理件数含义，不将其当作箱数或装卸单元"
        )
    if (
        reference_manifest.get("route_basis")
        != "ANONYMIZED_DERIVED_ACTUAL_DESTINATION_KEY_NOT_FIELD_ROUTE_AUDIT"
    ):
        error(
            "SOURCE_DESTINATION_MEANING_UNVERIFIED",
            "来源未确认匿名化目的地键含义，不将其当作现场线路",
        )
    if plan["reference_sha256"] != reference_manifest["reference_sha256"]:
        error("PLAN_REFERENCE_IDENTITY_MISMATCH", "保存计划引用的企业参考与当前核验参考不一致")
    lower = timestamp(plan["historical_start"])
    upper = lower + (timestamp(plan["end"]) - timestamp(plan["start"]))
    if lower < timestamp(reference["start"]) or upper > timestamp(reference["end"]):
        error("REFERENCE_WINDOW_UNCOVERED", "企业参考未覆盖保存计划的完整历史窗口")
    expected = [r for r in reference["records"] if lower <= timestamp(r["at"]) < upper]
    source_by_key = {r["source_record_key"]: r for r in expected}
    input_by_key = {r[4]: r for r in rows}
    duplicates = sum(count - 1 for count in Counter(r[4] for r in rows).values() if count > 1)
    if duplicates:
        error("DUPLICATE_INPUT_SOURCE", duplicates)
    try:
        with readonly(directory / "simulation.sqlite3") as db:
            saved = db.execute("SELECT id,at_text,quantity,lane,source_key FROM orders").fetchall()
            unknown_allocations = db.execute(
                "SELECT a.order_id FROM allocations a JOIN orders o ON o.id=a.order_id "
                "WHERE o.quantity IS NULL"
            ).fetchall()
        saved_by_key = {r[4]: list(r) for r in saved}
    except (OSError, sqlite3.Error) as exc:
        error("ARCHIVE_ROWS_UNREADABLE", type(exc).__name__)
        return report, checks
    if unknown_allocations:
        error("UNKNOWN_QUANTITY_ALLOCATED", len(unknown_allocations))

    for key in sorted(source_by_key.keys() | input_by_key.keys() | saved_by_key.keys()):
        source, item, archived = (
            source_by_key.get(key),
            input_by_key.get(key),
            saved_by_key.get(key),
        )
        differences = []
        if source is None:
            differences.append("EXTRA_INPUT_OR_ARCHIVE_SOURCE")
        if item is None:
            differences.append("MISSING_INPUT_SOURCE")
        if archived is None:
            differences.append("MISSING_ARCHIVE_SOURCE")
        if source and item:
            mapped = timestamp(plan["start"]) + (timestamp(source["at"]) - lower)
            if item[2] != source["quantity"]:
                differences.append("QUANTITY_MISMATCH")
            if item[3] != (source.get("route_key") or "待核对网点"):
                differences.append("DESTINATION_KEY_MISMATCH")
            if timestamp(item[1]) != mapped:
                differences.append("TIME_MAPPING_MISMATCH")
        if item and archived != item:
            differences.append("ARCHIVE_INPUT_ROW_MISMATCH")
        checks.append(
            {
                "source_key": key,
                "order_id": item[0] if item else None,
                "status": "FAIL" if differences else "PASS",
                "differences": differences,
            }
        )

    fixed_lanes = sorted({r.get("route_key") or "待核对网点" for r in reference["records"]})
    if plan["lane_catalog"] != fixed_lanes:
        error("LANE_CATALOG_MISMATCH", "固定车池线路目录与企业参考不一致")
    differences = Counter(code for row in checks for code in row["differences"])
    report["summary"] = {
        "reference_window_orders": len(expected),
        "input_orders": len(rows),
        "archive_orders": len(saved),
        "checked_source_keys": len(checks),
        "failed_rows": sum(row["status"] == "FAIL" for row in checks),
        "duplicate_input_sources": duplicates,
        "known_physical_pieces": sum(r["quantity"] or 0 for r in expected),
        "missing_quantity_orders": sum(r["quantity"] is None for r in expected),
        "unknown_quantity_allocations": len(unknown_allocations),
        "differences_by_code": dict(differences),
    }
    if not report["errors"] and not differences:
        report["status"] = "PASS_BOUNDED_CHAIN_ORIGINAL_WORKBOOKS_NOT_RECHECKED"
    return report, checks
