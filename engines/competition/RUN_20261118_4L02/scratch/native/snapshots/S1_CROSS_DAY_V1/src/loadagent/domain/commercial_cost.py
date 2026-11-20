"""Verified full-cost ledger and matched human-baseline comparison."""

from __future__ import annotations

from typing import Any, Mapping, Sequence


COMMERCIAL_COST_VERSION = "loadagent-commercial-cost-v1"
COST_COMPONENTS = (
    "fuel",
    "toll",
    "driver",
    "loading",
    "unloading",
    "empty_run",
    "waiting",
    "damage",
)
_HEX = set("0123456789ABCDEF")
_COST_STAGES = {"VERIFIED_QUOTE", "ACTUAL_SETTLED"}


def _issue(code: str, path: str, detail: str = "") -> dict[str, str]:
    return {"code": code, "path": path, "detail": detail}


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


def _audit_money_item(value: Any, path: str, issues: list[dict[str, str]]) -> float:
    if not isinstance(value, Mapping):
        issues.append(_issue("MISSING_COST_ITEM", path))
        return 0.0
    amount = _number(value.get("amount_yuan"))
    if amount is None or amount < 0:
        issues.append(_issue("INVALID_NON_NEGATIVE_NUMBER", f"{path}.amount_yuan"))
        amount = 0.0
    if str(value.get("status") or "").upper() != "VERIFIED":
        issues.append(_issue("COST_ITEM_NOT_VERIFIED", f"{path}.status"))
    if not _valid_sha256(value.get("evidence_sha256")):
        issues.append(_issue("INVALID_SHA256", f"{path}.evidence_sha256"))
    return amount


def audit_cost_record(record: Mapping[str, Any] | None) -> dict[str, Any]:
    value = dict(record or {})
    issues: list[dict[str, str]] = []
    for field in ("cost_record_id", "vehicle_id"):
        if not str(value.get(field) or "").strip():
            issues.append(_issue("MISSING_VALUE", field))
    if str(value.get("currency") or "").upper() != "CNY":
        issues.append(_issue("UNSUPPORTED_CURRENCY", "currency"))
    stage = str(value.get("cost_stage") or "").upper()
    if stage not in _COST_STAGES:
        issues.append(_issue("INVALID_COST_STAGE", "cost_stage"))

    quote = _audit_money_item(value.get("enterprise_quote"), "enterprise_quote", issues)
    raw_components = value.get("components")
    if not isinstance(raw_components, Mapping):
        issues.append(_issue("MISSING_OBJECT", "components"))
        raw_components = {}
    component_amounts = {
        component: _audit_money_item(
            raw_components.get(component),
            f"components.{component}",
            issues,
        )
        for component in COST_COMPONENTS
    }

    raw_includes = value.get("quote_includes")
    if not isinstance(raw_includes, list):
        issues.append(_issue("INVALID_LIST", "quote_includes"))
        raw_includes = []
    includes = [str(item).strip() for item in raw_includes]
    unknown = sorted(set(includes) - set(COST_COMPONENTS))
    if unknown:
        issues.append(_issue("UNKNOWN_QUOTE_COMPONENT", "quote_includes", ",".join(unknown)))
    if len(includes) != len(set(includes)):
        issues.append(_issue("DUPLICATE_QUOTE_COMPONENT", "quote_includes"))

    total = quote + sum(
        amount for component, amount in component_amounts.items() if component not in set(includes)
    )
    return {
        "schema_version": COMMERCIAL_COST_VERSION,
        "status": "VERIFIED" if not issues else "BLOCKED_DATA_ACCESS",
        "cost_record_id": str(value.get("cost_record_id") or ""),
        "vehicle_id": str(value.get("vehicle_id") or ""),
        "cost_stage": stage,
        "currency": str(value.get("currency") or "").upper(),
        "enterprise_quote_yuan": round(quote, 2),
        "component_amounts_yuan": {
            key: round(amount, 2) for key, amount in component_amounts.items()
        },
        "quote_includes": includes,
        "total_cost_yuan": round(total, 2),
        "issues": issues,
    }


def audit_commercial_plan(plan: Mapping[str, Any] | None) -> dict[str, Any]:
    value = dict(plan or {})
    issues: list[dict[str, str]] = []
    for field in ("plan_id", "batch_id"):
        if not str(value.get(field) or "").strip():
            issues.append(_issue("MISSING_VALUE", field))
    role = str(value.get("plan_role") or "").upper()
    if role not in {"SYSTEM", "HUMAN"}:
        issues.append(_issue("INVALID_PLAN_ROLE", "plan_role"))
    for field in ("cargo_sha256", "vehicle_pool_sha256", "constraints_sha256"):
        if not _valid_sha256(value.get(field)):
            issues.append(_issue("INVALID_SHA256", field))
    budget = _number(value.get("time_budget_seconds"))
    if budget is None or budget <= 0:
        issues.append(_issue("INVALID_POSITIVE_NUMBER", "time_budget_seconds"))

    stage = str(value.get("cost_stage") or "").upper()
    if stage not in _COST_STAGES:
        issues.append(_issue("INVALID_COST_STAGE", "cost_stage"))
    execution_status = str(value.get("actual_execution_status") or "").upper()
    allowed_execution = (
        {"VERIFIED_EXECUTED"}
        if stage == "ACTUAL_SETTLED"
        else {"VERIFIED_SHADOW", "VERIFIED_EXECUTED"}
    )
    if execution_status not in allowed_execution:
        issues.append(_issue("ACTUAL_EXECUTION_NOT_VERIFIED", "actual_execution_status"))

    counts: dict[str, int] = {}
    for field in (
        "total_orders",
        "on_time_orders",
        "unshipped_orders",
        "hard_failure_count",
        "manual_adjustment_count",
    ):
        number = _integer(value.get(field))
        if number is None or number < 0:
            issues.append(_issue("INVALID_NON_NEGATIVE_INTEGER", field))
            number = 0
        counts[field] = number
    if counts["total_orders"] <= 0:
        issues.append(_issue("EMPTY_BATCH", "total_orders"))
    for field in ("on_time_orders", "unshipped_orders"):
        if counts[field] > counts["total_orders"]:
            issues.append(_issue("COUNT_EXCEEDS_TOTAL", field))

    revenue = _number(value.get("revenue_yuan"))
    if revenue is None or revenue < 0:
        issues.append(_issue("INVALID_NON_NEGATIVE_NUMBER", "revenue_yuan"))
        revenue = 0.0
    if str(value.get("revenue_status") or "").upper() != "VERIFIED":
        issues.append(_issue("REVENUE_NOT_VERIFIED", "revenue_status"))
    if not _valid_sha256(value.get("revenue_evidence_sha256")):
        issues.append(_issue("INVALID_SHA256", "revenue_evidence_sha256"))

    raw_records = value.get("cost_records")
    if not isinstance(raw_records, list) or not raw_records:
        issues.append(_issue("MISSING_COST_RECORDS", "cost_records"))
        raw_records = []
    cost_audits = [audit_cost_record(record) for record in raw_records]
    for index, audit in enumerate(cost_audits):
        if audit["status"] != "VERIFIED":
            for issue in audit["issues"]:
                issues.append(
                    {
                        **issue,
                        "path": f"cost_records[{index}].{issue['path']}",
                    }
                )
        if audit["cost_stage"] != stage:
            issues.append(_issue("COST_STAGE_MISMATCH", f"cost_records[{index}].cost_stage"))
    record_ids = [audit["cost_record_id"] for audit in cost_audits]
    if len(record_ids) != len(set(record_ids)):
        issues.append(_issue("DUPLICATE_COST_RECORD_ID", "cost_records"))

    total_cost = sum(audit["total_cost_yuan"] for audit in cost_audits)
    return {
        "schema_version": COMMERCIAL_COST_VERSION,
        "status": "VERIFIED" if not issues else "BLOCKED_DATA_ACCESS",
        "plan_id": str(value.get("plan_id") or ""),
        "batch_id": str(value.get("batch_id") or ""),
        "plan_role": role,
        "cargo_sha256": str(value.get("cargo_sha256") or "").upper(),
        "vehicle_pool_sha256": str(value.get("vehicle_pool_sha256") or "").upper(),
        "constraints_sha256": str(value.get("constraints_sha256") or "").upper(),
        "time_budget_seconds": budget,
        "cost_stage": stage,
        "actual_execution_status": execution_status,
        **counts,
        "revenue_yuan": round(revenue, 2),
        "total_cost_yuan": round(total_cost, 2),
        "profit_yuan": round(revenue - total_cost, 2),
        "cost_records": cost_audits,
        "issues": issues,
    }


def compare_matched_plans(
    system_plan: Mapping[str, Any],
    human_plan: Mapping[str, Any],
) -> dict[str, Any]:
    system = audit_commercial_plan(system_plan)
    human = audit_commercial_plan(human_plan)
    issues: list[dict[str, str]] = []
    for prefix, audit in (("system_plan", system), ("human_plan", human)):
        for issue in audit["issues"]:
            issues.append({**issue, "path": f"{prefix}.{issue['path']}"})
    if system["plan_role"] != "SYSTEM":
        issues.append(_issue("EXPECTED_SYSTEM_PLAN", "system_plan.plan_role"))
    if human["plan_role"] != "HUMAN":
        issues.append(_issue("EXPECTED_HUMAN_PLAN", "human_plan.plan_role"))
    if issues:
        return {
            "schema_version": COMMERCIAL_COST_VERSION,
            "status": "BLOCKED_DATA_ACCESS",
            "commercial_profit_proven": False,
            "issues": issues,
            "system": system,
            "human": human,
        }

    matched_fields = (
        "batch_id",
        "cargo_sha256",
        "vehicle_pool_sha256",
        "constraints_sha256",
        "time_budget_seconds",
        "cost_stage",
        "total_orders",
        "revenue_yuan",
    )
    mismatches = [field for field in matched_fields if system[field] != human[field]]
    if mismatches:
        return {
            "schema_version": COMMERCIAL_COST_VERSION,
            "status": "BLOCKED_UNMATCHED_COMPARISON",
            "commercial_profit_proven": False,
            "mismatched_fields": mismatches,
            "issues": [],
            "system": system,
            "human": human,
        }

    hard_gate_passed = bool(
        system["hard_failure_count"] == 0
        and system["on_time_orders"] >= human["on_time_orders"]
        and system["unshipped_orders"] <= human["unshipped_orders"]
    )
    savings = human["total_cost_yuan"] - system["total_cost_yuan"]
    actual = system["cost_stage"] == "ACTUAL_SETTLED"
    commercial_profit_proven = bool(
        actual and hard_gate_passed and system["profit_yuan"] > 0 and savings > 0
    )
    if not hard_gate_passed:
        status = "NO_GO"
    elif actual:
        status = "VERIFIED_ACTUAL_COMPARISON"
    else:
        status = "VERIFIED_QUOTED_COMPARISON"
    return {
        "schema_version": COMMERCIAL_COST_VERSION,
        "status": status,
        "hard_gate_passed": hard_gate_passed,
        "commercial_profit_proven": commercial_profit_proven,
        "system_profitable": system["profit_yuan"] > 0,
        "cost_savings_yuan": round(savings, 2),
        "profit_uplift_yuan": round(system["profit_yuan"] - human["profit_yuan"], 2),
        "issues": [],
        "system": system,
        "human": human,
    }
