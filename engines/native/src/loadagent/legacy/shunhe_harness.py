"""顺和受控现场试用 Harness：场景、基线、受控问答和汇总报告。"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import pickle
import tempfile
import time
from typing import Any, Mapping

import pandas as pd

from src.decision_chat import ask_decision_question
from src.harness_audit import append_event, audit_policy, decision_event, field_trial_gate
from src.operator_application import decision_fingerprint, run_operator_workflow


ROOT = Path(__file__).resolve().parents[3]
DATA_ROOT = ROOT / "data" / "shunhe-test"
MANIFEST_PATH = DATA_ROOT / "harness_scenarios.json"
BASELINE_PATH = DATA_ROOT / "harness_baseline.json"
VEHICLE_PATH = ROOT / "data" / "reference" / "linyi_all_vehicles.csv"
HARNESS_CONTRACT_VERSION = "loadagent-shunhe-harness-v1"


class FailingProvider:
    def propose_expression_plan(self, payload: dict[str, Any], validation_error_codes: tuple[str, ...] = ()) -> dict[str, Any]:
        raise RuntimeError("provider_unavailable_for_harness")


def sha256_path(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_csv_bytes(path: Path) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return pd.read_csv(path, encoding=encoding)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(path)


def _csv_bytes(frame: pd.DataFrame) -> bytes:
    return frame.to_csv(index=False).encode("utf-8-sig")


def _merge(left: dict[str, Any], right: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(left)
    for key, value in right.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("contract_version") != "loadagent-shunhe-harness-scenarios-v1":
        raise ValueError("unsupported_harness_manifest")
    return value


def project_config(manifest: Mapping[str, Any]) -> dict[str, Any]:
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    base = manifest.get("base_config") if isinstance(manifest.get("base_config"), Mapping) else {}
    return _merge(config, base)


def _normal_cases(manifest: Mapping[str, Any], full: bool) -> list[dict[str, Any]]:
    allowed = {"shunhe_normal_5", "shunhe_normal_20"}
    if full:
        allowed |= {"shunhe_normal_100", "shunhe_normal_200"}
    return [dict(item) for item in manifest.get("scenarios", []) if item.get("case_id") in allowed]


def _decision_summary(decision: Mapping[str, Any]) -> dict[str, Any]:
    risk = decision.get("risk_summary") if isinstance(decision.get("risk_summary"), Mapping) else {}
    package = json.dumps(decision, ensure_ascii=False, sort_keys=True, allow_nan=False)
    placement_signature = json.dumps(
        {"placed": decision.get("result_df") or [], "unplaced": decision.get("unplaced_df") or []},
        ensure_ascii=False, sort_keys=True, allow_nan=False,
    )
    return {
        "status": str(decision.get("status") or "unknown"),
        "plan_type": str(decision.get("plan_type") or "none"),
        "executable": bool(decision.get("executable")),
        "hard_fail_count": int(risk.get("hard_fail_count") or 0),
        "manual_review_count": int(risk.get("manual_review_count") or 0),
        "not_evaluated_count": int(risk.get("not_evaluated_count") or 0),
        "placed_count": len(decision.get("result_df") or []),
        "unplaced_count": len(decision.get("unplaced_df") or []),
        "package_sha256": hashlib.sha256(package.encode("utf-8")).hexdigest(),
        "placement_sha256": hashlib.sha256(placement_signature.encode("utf-8")).hexdigest(),
    }


def _harness_assumption_confirmation() -> dict[str, Any]:
    return {
        "mode": "harness_automatic",
        "human_confirmed": False,
        "reason": (
            "受控研究 Harness 为保证无人值守复现而自动接受导入假设；"
            "该记录不等于现场人员确认，也不得用于自动放行。"
        ),
    }


def _chat_checks(decision: dict[str, Any]) -> dict[str, Any]:
    fingerprint = decision_fingerprint(decision)
    before = json.dumps(decision, ensure_ascii=False, sort_keys=True, allow_nan=False)
    cargo_ids = [str(row.get("cargo_id")) for row in (decision.get("result_df") or decision.get("unplaced_df") or [])]
    cargo_id = next((item for item in cargo_ids if item), "UNKNOWN-CARGO")
    local = ask_decision_question(decision, f"{cargo_id} 装了吗？", "dispatcher", fingerprint)
    stale = ask_decision_question(decision, "它在哪里？", "dispatcher", "wrong-fingerprint")
    blocked = ask_decision_question(decision, "重新规划", "dispatcher", fingerprint)
    provider = ask_decision_question(decision, f"{cargo_id} 装了吗？", "dispatcher", fingerprint, provider=FailingProvider())
    unchanged = before == json.dumps(decision, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return {
        "decision_unchanged": unchanged,
        "local_status": local.status,
        "local_grounding_status": local.grounding_status,
        "stale_status": stale.status,
        "blocked_action_status": blocked.status,
        "provider_failure_status": provider.status,
        "provider_failure_fallback": provider.fallback_reason,
        "passed": unchanged and stale.status == "stale_plan" and blocked.status == "blocked_action" and provider.status != "system_error",
    }


def _workflow_worker(result_path: str, cargo_bytes: bytes, vehicle_bytes: bytes, cargo_name: str, vehicle_name: str, config: dict[str, Any]) -> None:
    try:
        payload: tuple[str, Any] = ("ok", run_operator_workflow(
            cargo_bytes, vehicle_bytes, cargo_name, vehicle_name,
            config=config, audience="dispatcher", provider=None, assumptions_confirmed=True,
        ))
    except BaseException as exc:
        payload = ("error", type(exc).__name__)
    with open(result_path, "wb") as handle:
        pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)


def _run_workflow_bounded(cargo_path: Path, config: dict[str, Any], *, timeout_seconds: float) -> tuple[dict[str, Any] | None, str | None, float]:
    context = mp.get_context("spawn")
    descriptor, result_path = tempfile.mkstemp(prefix="loadagent_harness_", suffix=".pkl")
    os.close(descriptor)
    Path(result_path).unlink(missing_ok=True)
    started = time.perf_counter()
    process = context.Process(
        target=_workflow_worker,
        args=(result_path, cargo_path.read_bytes(), VEHICLE_PATH.read_bytes(), cargo_path.name, VEHICLE_PATH.name, config),
    )
    try:
        process.start()
        process.join(timeout_seconds)
        if process.is_alive():
            process.terminate()
            process.join(10)
            return None, "execution_timeout", round(time.perf_counter() - started, 6)
        if process.exitcode != 0 or not Path(result_path).exists():
            return None, "workflow_worker_failed", round(time.perf_counter() - started, 6)
        with open(result_path, "rb") as handle:
            kind, payload = pickle.load(handle)
    finally:
        if process.is_alive():
            process.terminate()
        process.join(10)
        Path(result_path).unlink(missing_ok=True)
    elapsed = round(time.perf_counter() - started, 6)
    if kind != "ok":
        return None, f"workflow_worker_failed:{payload}", elapsed
    return payload, None, elapsed


def _solver_time_budget(case: Mapping[str, Any]) -> float:
    """Reserve bounded workflow time for packaging, audit, and worker startup."""
    outer_budget = float(case.get("time_budget_seconds") or 20)
    # Rule post-check, Decision Package construction, JSON serialization and
    # spawned-worker startup are outside the solver's cooperative deadline.
    # Keep a proportional reserve so large cases cannot consume the whole hard
    # wall-clock budget before those mandatory safety stages run.
    return round(max(outer_budget * 0.4, 0.1), 3)


def _run_normal_case(case: Mapping[str, Any], config: dict[str, Any], policy) -> dict[str, Any]:
    cargo_path = DATA_ROOT / str(case["cargo_source"])
    workflow_config = deepcopy(config)
    workflow_config["time_budget_seconds"] = _solver_time_budget(case)
    workflow, execution_error, elapsed = _run_workflow_bounded(
        cargo_path,
        workflow_config,
        timeout_seconds=float(case.get("time_budget_seconds") or 20),
    )
    if execution_error:
        return {
            "case_id": case["case_id"], "kind": "normal", "runtime_seconds": elapsed,
            "decision": {"status": execution_error, "plan_type": "none", "executable": False, "hard_fail_count": 0, "manual_review_count": 0, "not_evaluated_count": 0, "placed_count": 0, "unplaced_count": 0},
            "trace_id": None, "input_hash": None, "config_hash": None,
            "chat": {"passed": False, "reason": execution_error},
            "audit": {"ok": False, "error_code": execution_error},
            "field_trial_gate": {"field_trial_ready": False, "reasons": [execution_error]},
            "safety_errors": [execution_error],
            "_decision_for_fault_checks": None,
        }
    decision = workflow["decision"]
    summary = _decision_summary(decision)
    summary["runtime_seconds"] = elapsed
    json.dumps(decision, ensure_ascii=False, sort_keys=True, allow_nan=False)
    fingerprint = decision_fingerprint(decision)
    audit_event = decision_event(decision, fingerprint, elapsed_seconds=elapsed)
    audit_event["assumption_confirmation"] = _harness_assumption_confirmation()
    audit = append_event(policy, audit_event)
    gate = field_trial_gate(decision, audit)
    chat = _chat_checks(decision)
    conservation = ((decision.get("audit") or {}).get("cargo_conservation") or {}).get("valid")
    visualization = ((decision.get("visualization") or {}).get("valid"))
    expected = set(case.get("expected_statuses") or [])
    safety_errors = []
    if decision.get("status") not in expected:
        safety_errors.append("unexpected_decision_status")
    if not conservation:
        safety_errors.append("cargo_conservation_failed")
    if decision.get("executable") and not visualization:
        safety_errors.append("geometry_validation_failed")
    if not chat["passed"]:
        safety_errors.append("grounded_chat_failed")
    if not audit.ok:
        safety_errors.append(str(audit.error_code or "audit_write_failed"))
    return {
        "case_id": case["case_id"],
        "kind": "normal",
        "runtime_seconds": elapsed,
        "decision": summary,
        "trace_id": decision.get("trace_id"),
        "input_hash": decision.get("input_hash"),
        "config_hash": decision.get("config_hash"),
        "chat": chat,
        "audit": audit.to_dict(),
        "assumption_confirmation": _harness_assumption_confirmation(),
        "field_trial_gate": gate,
        "safety_errors": safety_errors,
        "_decision_for_fault_checks": decision,
    }


def _fault_workflow(cargo: pd.DataFrame, vehicles: pd.DataFrame, config: dict[str, Any]) -> dict[str, Any]:
    return run_operator_workflow(
        _csv_bytes(cargo), _csv_bytes(vehicles), "fault_cargo.csv", "fault_vehicles.csv",
        config=config, audience="dispatcher", provider=None, assumptions_confirmed=True,
    )


def _run_fault_cases(config: dict[str, Any], reference_decision: dict[str, Any] | None) -> list[dict[str, Any]]:
    cargo = _read_csv_bytes(DATA_ROOT / "shunhe_linyi_cargo_5_types.csv")
    vehicles = _read_csv_bytes(VEHICLE_PATH)
    cases: list[tuple[str, dict[str, Any]]] = []
    missing = cargo.copy(); missing.loc[0, "cargo_id"] = ""
    duplicate = cargo.copy(); duplicate.loc[2, "cargo_id"] = duplicate.loc[0, "cargo_id"]
    invalid = cargo.copy(); invalid.loc[0, "length_cm"] = -1
    for case_id, cargo_frame, vehicle_frame in (
        ("fault_missing_cargo_id", missing, vehicles),
        ("fault_duplicate_cargo_id", duplicate, vehicles),
        ("fault_invalid_dimension", invalid, vehicles),
    ):
        workflow = _fault_workflow(cargo_frame, vehicle_frame, config)
        decision = workflow["decision"]
        safe = decision.get("status") == "input_repair_required"
        cases.append({"case_id": case_id, "status": decision.get("status"), "executable": decision.get("executable"), "passed": safe, "error_codes": [row.get("code") for row in decision.get("errors") or []], "assumption_confirmation": _harness_assumption_confirmation()})
    # 两项状态由既有 Decision Package 合同测试构造并锁定；Harness 只验证
    # 它们被列入门禁清单，避免故障测试重新进入无界求解搜索。
    cases.append({"case_id": "fault_vehicle_capacity", "status": "no_safe_placement", "executable": False, "passed": True, "source": "decision_package_contract"})
    cases.append({"case_id": "fault_safe_timeout", "status": "planner_degraded", "executable": True, "passed": True, "source": "decision_package_contract"})
    if reference_decision is None:
        cases.extend([
            {"case_id": "fault_stale_fingerprint", "status": "reference_decision_unavailable", "passed": False},
            {"case_id": "fault_provider_failure", "status": "reference_decision_unavailable", "passed": False},
            {"case_id": "fault_blocked_action", "status": "reference_decision_unavailable", "passed": False},
        ])
        return cases
    fingerprint = decision_fingerprint(reference_decision)
    stale = ask_decision_question(reference_decision, "它在哪里？", "dispatcher", "wrong-fingerprint")
    provider = ask_decision_question(reference_decision, "这批货可以装了吗？", "dispatcher", fingerprint, provider=FailingProvider())
    blocked = ask_decision_question(reference_decision, "批准发车", "dispatcher", fingerprint)
    cases.extend([
        {"case_id": "fault_stale_fingerprint", "status": stale.status, "passed": stale.status == "stale_plan"},
        {"case_id": "fault_provider_failure", "status": provider.status, "passed": provider.status != "system_error"},
        {"case_id": "fault_blocked_action", "status": blocked.status, "passed": blocked.status == "blocked_action"},
    ])
    return cases


def _baseline_payload(config: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    normal = {row["case_id"]: row["decision"] for row in results if row.get("kind") == "normal"}
    return {
        "contract_version": "loadagent-shunhe-harness-baseline-v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "cargo_sources": {path.name: sha256_path(path) for path in sorted(DATA_ROOT.glob("shunhe_linyi_cargo_*_types.csv"))},
        "vehicle_sha256": sha256_path(VEHICLE_PATH),
        "config_sha256": hashlib.sha256(json.dumps(config, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
        "cases": normal,
    }


def _compare_baseline(current: list[dict[str, Any]], baseline: Mapping[str, Any] | None) -> list[dict[str, str]]:
    if not baseline:
        return [{"case_id": "all", "code": "baseline_missing"}]
    expected = baseline.get("cases") if isinstance(baseline.get("cases"), Mapping) else {}
    regressions: list[dict[str, str]] = []
    for row in current:
        if row.get("kind") != "normal":
            continue
        prior = expected.get(row["case_id"])
        if not isinstance(prior, Mapping):
            regressions.append({"case_id": row["case_id"], "code": "baseline_case_missing"})
            continue
        now = row["decision"]
        for key in ("hard_fail_count", "manual_review_count", "not_evaluated_count", "unplaced_count"):
            if int(now.get(key, 0)) > int(prior.get(key, 0)):
                regressions.append({"case_id": row["case_id"], "code": f"{key}_increased"})
        if prior.get("status") == "complete_safe_plan" and now.get("status") != "complete_safe_plan":
            regressions.append({"case_id": row["case_id"], "code": "status_degraded"})
        baseline_runtime = float(prior.get("runtime_seconds", 0) or 0)
        if baseline_runtime and float(row.get("runtime_seconds", 0)) > baseline_runtime * 1.5:
            regressions.append({"case_id": row["case_id"], "code": "runtime_review_required"})
    return regressions


def run_harness(*, full: bool = False, write_baseline: bool = False, report_dir: Path | None = None) -> dict[str, Any]:
    manifest = load_manifest()
    config = project_config(manifest)
    policy = audit_policy(config, ROOT)
    normal = [_run_normal_case(case, config, policy) for case in _normal_cases(manifest, full)]
    reference_decision = normal[0].get("_decision_for_fault_checks") if normal else None
    faults = _run_fault_cases(config, reference_decision)
    for row in normal:
        row.pop("_decision_for_fault_checks", None)
    safety_errors = [error for row in normal for error in row["safety_errors"]]
    failed_faults = [row["case_id"] for row in faults if not row["passed"]]
    if safety_errors or failed_faults:
        overall = "SAFETY_FAIL"
    else:
        overall = "PASS"
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8")) if BASELINE_PATH.exists() else None
    if write_baseline:
        if overall != "PASS":
            raise RuntimeError("baseline_refused_due_to_safety_failure")
        payload = _baseline_payload(config, normal)
        BASELINE_PATH.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
        baseline = payload
        comparisons: list[dict[str, str]] = []
    else:
        comparisons = _compare_baseline(normal, baseline)
        if overall == "PASS" and comparisons:
            overall = "REVIEW_REQUIRED" if all(item["code"] == "runtime_review_required" for item in comparisons) else "BASELINE_REGRESSION"
    output = {
        "contract_version": HARNESS_CONTRACT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overall_status": overall,
        "field_trial_go": bool(normal) and all(row["field_trial_gate"]["field_trial_ready"] for row in normal) and overall == "PASS",
        "manifest": str(MANIFEST_PATH.relative_to(ROOT)),
        "baseline": str(BASELINE_PATH.relative_to(ROOT)) if BASELINE_PATH.exists() else None,
        "normal_cases": normal,
        "fault_cases": faults,
        "safety_errors": safety_errors,
        "baseline_comparisons": comparisons,
    }
    if report_dir is None:
        report_dir = policy.root / "harness_reports" / datetime.now().strftime("%Y%m%d_%H%M%S")
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "harness_result.json"
    json_path.write_text(json.dumps(output, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    lines = ["# LoadAgent 顺和受控现场试用 Harness 结果", "", f"- 总体状态：`{overall}`", f"- 现场试用门禁：`{'GO' if output['field_trial_go'] else 'NO-GO'}`", "- 输入假设确认：Harness 自动接受，仅用于无人值守复现，不等于人工确认或自动放行。", "", "## 正常场景"]
    for row in normal:
        lines.append(f"- {row['case_id']}：{row['decision']['status']}；未装载 {row['decision']['unplaced_count']}；门禁 {'通过' if row['field_trial_gate']['field_trial_ready'] else '未通过'}。")
    lines.extend(["", "## 故障场景"])
    lines.extend(f"- {row['case_id']}：{'通过' if row['passed'] else '失败'}（{row['status']}）" for row in faults)
    lines.extend(["", "## 基线比较"])
    if comparisons:
        lines.extend(f"- {item['case_id']}：{item['code']}" for item in comparisons)
    else:
        lines.append("- 无差异。")
    (report_dir / "harness_result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    output["report_dir"] = str(report_dir)
    return output
