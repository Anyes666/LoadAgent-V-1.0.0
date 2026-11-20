"""Versioned business rules for dispatch timing, pooling, and B004."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


BUSINESS_CONTRACT_VERSION = "loadagent-business-contract-v1"
CONTRACT_STATUSES = {"PROVISIONAL", "APPROVED", "BLOCKED_DATA_ACCESS"}


def contract_sha256(contract: Mapping[str, Any]) -> str:
    payload = json.dumps(
        contract,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest().upper()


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


def parse_hhmm(value: Any) -> float | None:
    text = str(value or "").strip()
    parts = text.split(":")
    if len(parts) != 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour + minute / 60.0


def _audit_windows(
    value: Any,
    path: str,
    issues: list[dict[str, str]],
) -> list[tuple[float, float]]:
    if not isinstance(value, list) or not value:
        issues.append(_issue("MISSING_VALUE", path, "at least one window is required"))
        return []
    windows: list[tuple[float, float]] = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(item, Mapping):
            issues.append(_issue("INVALID_TYPE", item_path, "window must be an object"))
            continue
        start = parse_hhmm(item.get("start"))
        end = parse_hhmm(item.get("end"))
        if start is None or end is None or start >= end:
            issues.append(_issue("INVALID_TIME_WINDOW", item_path, "expected start < end in HH:MM"))
            continue
        windows.append((start, end))
    return windows


def audit_business_contract(contract: Mapping[str, Any] | None) -> dict[str, Any]:
    issues: list[dict[str, str]] = []
    value = dict(contract or {})
    if value.get("schema_version") != BUSINESS_CONTRACT_VERSION:
        issues.append(_issue("SCHEMA_VERSION_MISMATCH", "schema_version"))

    for path in ("contract_id", "lane_id", "timezone"):
        if not str(value.get(path) or "").strip():
            issues.append(_issue("MISSING_VALUE", path))

    status = str(value.get("status") or "").strip().upper()
    if status not in CONTRACT_STATUSES:
        issues.append(_issue("INVALID_ENUM", "status", status))

    revision = value.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        issues.append(_issue("INVALID_INTEGER", "revision"))

    timezone_name = str(value.get("timezone") or "")
    if timezone_name:
        try:
            ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError:
            issues.append(_issue("INVALID_TIMEZONE", "timezone", timezone_name))

    fulfillment = value.get("fulfillment")
    if not isinstance(fulfillment, Mapping):
        issues.append(_issue("MISSING_OBJECT", "fulfillment"))
        fulfillment = {}
    same_day = fulfillment.get("same_day_service_levels")
    if not isinstance(same_day, list) or not all(str(item).strip() for item in same_day):
        issues.append(_issue("INVALID_LIST", "fulfillment.same_day_service_levels"))
    cutoff = parse_hhmm(fulfillment.get("latest_dispatch_time"))
    if cutoff is None:
        issues.append(_issue("INVALID_TIME", "fulfillment.latest_dispatch_time"))
    carryover = fulfillment.get("default_max_carryover_days")
    if isinstance(carryover, bool) or not isinstance(carryover, int) or carryover < 0:
        issues.append(_issue("INVALID_INTEGER", "fulfillment.default_max_carryover_days"))
    for field in (
        "breach_cost_yuan_per_order",
        "waiting_cost_yuan_per_order_hour",
    ):
        number = _number(fulfillment.get(field))
        if number is None or number < 0:
            issues.append(_issue("INVALID_NON_NEGATIVE_NUMBER", f"fulfillment.{field}"))

    pooling = value.get("pooling")
    if not isinstance(pooling, Mapping):
        issues.append(_issue("MISSING_OBJECT", "pooling"))
        pooling = {}
    for field in ("allow_cross_customer", "allow_cross_destination", "allow_order_split"):
        if not isinstance(pooling.get(field), bool):
            issues.append(_issue("INVALID_BOOLEAN", f"pooling.{field}"))
    max_destinations = pooling.get("max_destinations_per_dispatch")
    if (
        isinstance(max_destinations, bool)
        or not isinstance(max_destinations, int)
        or max_destinations < 1
    ):
        issues.append(_issue("INVALID_INTEGER", "pooling.max_destinations_per_dispatch"))

    driver_windows = _audit_windows(value.get("driver_windows"), "driver_windows", issues)
    dock_windows = _audit_windows(value.get("dock_windows"), "dock_windows", issues)
    if cutoff is not None and driver_windows and dock_windows:
        overlap = any(
            max(driver_start, dock_start) <= min(driver_end, dock_end, cutoff)
            for driver_start, driver_end in driver_windows
            for dock_start, dock_end in dock_windows
        )
        if not overlap:
            issues.append(_issue("NO_DRIVER_DOCK_WINDOW_OVERLAP", "driver_windows"))

    b004 = value.get("b004")
    if not isinstance(b004, Mapping):
        issues.append(_issue("MISSING_OBJECT", "b004"))
        b004 = {}
    threshold = _number(b004.get("threshold"))
    if threshold is None or not 0.0 < threshold <= 1.0:
        issues.append(_issue("INVALID_RATIO", "b004.threshold"))
    calibration_status = str(b004.get("calibration_status") or "").upper()
    if calibration_status not in {"APPROVED", "PROVISIONAL", "BLOCKED_DATA_ACCESS"}:
        issues.append(_issue("INVALID_ENUM", "b004.calibration_status"))
    evidence_sha256 = str(b004.get("evidence_sha256") or "").strip().upper()
    if calibration_status == "APPROVED" and (
        len(evidence_sha256) != 64
        or any(char not in "0123456789ABCDEF" for char in evidence_sha256)
    ):
        issues.append(_issue("INVALID_SHA256", "b004.evidence_sha256"))

    approval = value.get("approval")
    if not isinstance(approval, Mapping):
        approval = {}
    if status == "APPROVED":
        for field in ("approved_by", "approved_at", "evidence_sha256"):
            if not str(approval.get(field) or "").strip():
                issues.append(_issue("MISSING_APPROVAL_EVIDENCE", f"approval.{field}"))

    commercial_use_allowed = bool(
        not issues and status == "APPROVED" and calibration_status == "APPROVED"
    )
    if issues:
        audit_status = (
            "BLOCKED_DATA_ACCESS"
            if any(
                item["code"].startswith("MISSING_") or item["code"] == "INVALID_SHA256"
                for item in issues
            )
            else "INVALID"
        )
    elif commercial_use_allowed:
        audit_status = "APPROVED"
    else:
        audit_status = status
    return {
        "contract_version": BUSINESS_CONTRACT_VERSION,
        "contract_id": str(value.get("contract_id") or ""),
        "revision": revision,
        "contract_sha256": contract_sha256(value),
        "status": audit_status,
        "declared_status": status,
        "operational_fields_valid": not issues,
        "commercial_use_allowed": commercial_use_allowed,
        "issues": issues,
    }


def require_operational_contract(contract: Mapping[str, Any]) -> dict[str, Any]:
    audit = audit_business_contract(contract)
    if not audit["operational_fields_valid"]:
        codes = ",".join(sorted({item["code"] for item in audit["issues"]}))
        raise ValueError(f"business_contract_not_operational:{codes}")
    return audit


def effective_dispatch_cutoff_hour(contract: Mapping[str, Any]) -> float:
    require_operational_contract(contract)
    fulfillment = contract["fulfillment"]
    cutoff = parse_hhmm(fulfillment["latest_dispatch_time"])
    driver_end = max(parse_hhmm(item["end"]) for item in contract["driver_windows"])
    dock_end = max(parse_hhmm(item["end"]) for item in contract["dock_windows"])
    return min(float(cutoff), float(driver_end), float(dock_end))


def dispatch_window_open(contract: Mapping[str, Any], hour: float) -> bool:
    require_operational_contract(contract)
    value = float(hour)
    if value > effective_dispatch_cutoff_hour(contract) + 1e-9:
        return False

    def in_any(windows: Sequence[Mapping[str, Any]]) -> bool:
        return any(
            float(parse_hhmm(item["start"])) - 1e-9
            <= value
            <= float(parse_hhmm(item["end"])) + 1e-9
            for item in windows
        )

    return in_any(contract["driver_windows"]) and in_any(contract["dock_windows"])


def apply_contract_to_order(
    order: Mapping[str, Any], contract: Mapping[str, Any]
) -> dict[str, Any]:
    audit = require_operational_contract(contract)
    result = dict(order)
    fulfillment = contract["fulfillment"]
    service_level = str(result.get("service_level") or "standard").strip().lower()
    same_day_levels = {str(item).strip().lower() for item in fulfillment["same_day_service_levels"]}
    same_day = bool(result.get("urgent") or result.get("fresh") or service_level in same_day_levels)
    max_carryover = 0 if same_day else int(fulfillment["default_max_carryover_days"])
    result.update(
        {
            "service_level": service_level,
            "must_ship_same_day": same_day,
            "max_delay_days": max_carryover,
            "contract_max_carryover_days": max_carryover,
            "latest_dispatch_time": fulfillment["latest_dispatch_time"],
            "breach_cost_yuan": float(fulfillment["breach_cost_yuan_per_order"]),
            "waiting_cost_yuan_per_hour": float(fulfillment["waiting_cost_yuan_per_order_hour"]),
            "business_contract_id": audit["contract_id"],
            "business_contract_revision": audit["revision"],
            "business_contract_sha256": audit["contract_sha256"],
            "business_contract_status": audit["declared_status"],
        }
    )
    return result


def order_dispatch_obligation(order: Mapping[str, Any], *, day: int, hour: float) -> dict[str, Any]:
    arrival_day = int(order.get("arrival_day") or day)
    max_carryover = int(
        order.get("contract_max_carryover_days", order.get("max_delay_days", 0)) or 0
    )
    deadline_day = int(order.get("deadline_day") or arrival_day + max_carryover)
    cutoff = parse_hhmm(order.get("latest_dispatch_time"))
    if cutoff is None:
        cutoff = 24.0
    due = day > deadline_day or (day == deadline_day and hour >= cutoff - 1e-9)
    overdue = day > deadline_day or (day == deadline_day and hour > cutoff + 1e-9)
    elapsed_hours = max(
        0.0,
        (int(day) - arrival_day) * 24.0 + float(hour) - float(order.get("arrival_hour") or 0.0),
    )
    return {
        "order_id": str(order.get("order_id") or ""),
        "deadline_day": deadline_day,
        "latest_dispatch_time": order.get("latest_dispatch_time"),
        "due": due,
        "overdue": overdue,
        "waiting_hours": round(elapsed_hours, 4),
        "waiting_cost_yuan": round(
            elapsed_hours * float(order.get("waiting_cost_yuan_per_hour") or 0.0),
            2,
        ),
        "breach_cost_yuan": float(order.get("breach_cost_yuan") or 0.0) if overdue else 0.0,
    }


def pooling_compatible(
    selected: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    contract: Mapping[str, Any],
) -> bool:
    require_operational_contract(contract)
    if not selected:
        return True
    pooling = contract["pooling"]
    rows = [*selected, candidate]
    if not pooling["allow_cross_customer"]:
        customers = {str(row.get("customer_id") or "").strip() for row in rows}
        if "" in customers or len(customers) > 1:
            return False
    destinations = {str(row.get("destination") or "").strip() for row in rows}
    if "" in destinations:
        return False
    if not pooling["allow_cross_destination"] and len(destinations) > 1:
        return False
    return len(destinations) <= int(pooling["max_destinations_per_dispatch"])


def approved_b004_threshold(contract: Mapping[str, Any]) -> float:
    audit = audit_business_contract(contract)
    if not audit["commercial_use_allowed"]:
        raise ValueError("b004_not_approved_for_commercial_use")
    return float(contract["b004"]["threshold"])


def approval_timestamp_valid(value: str) -> bool:
    try:
        datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


# Approved ASSUMED research pooling; separate from the S1 boolean helper.
def pooling_facts_hash(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def pooling_policy_hash(matrix):
    return pooling_facts_hash({key: value for key, value in matrix.items() if key != "content_hash"})


def _pooling_identifier(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _pooling_time(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("timezone required")
    return result


def validate_pooling_policy(permission_matrix, *, evaluation_context):
    """Return policy evidence errors; never authorizes an order group."""
    p = permission_matrix if isinstance(permission_matrix, dict) else {}
    required = {"schema", "permission_id", "permission_version", "permission_source", "assumption_status",
                "valid_from", "valid_to", "visible_at", "scope", "dimensions", "group_limits",
                "destination_catalog", "route_template", "content_hash", "required_order_fields"}
    if not isinstance(permission_matrix, dict) or not required.issubset(p):
        return ["POOL_MATRIX_INCOMPLETE"]
    try:
        if p["schema"] != "research-pooling-policy-v1" or p["assumption_status"] != "ASSUMED":
            return ["POOL_MATRIX_SCHEMA_OR_SOURCE_INVALID"]
        if not all(_pooling_identifier(p[key]) for key in ("permission_id", "permission_version")):
            return ["POOL_MATRIX_INCOMPLETE"]
        for key in ("scenario_ids", "lane_ids"):
            values = p["scope"][key]
            if not isinstance(values, list) or not values or not all(_pooling_identifier(v) for v in values) or len(set(values)) != len(values):
                return ["POOL_SCOPE_UNVERIFIED"]
        if (not _pooling_identifier(p["destination_catalog"]["version"]) or
                not _pooling_identifier(p["route_template"]["route_id"]) or
                not _pooling_identifier(p["route_template"]["version"])):
            return ["POOL_MATRIX_INCOMPLETE"]
        if (not isinstance(p["destination_catalog"]["nodes"], list) or not p["destination_catalog"]["nodes"] or
                not isinstance(p["route_template"]["ordered_nodes"], list) or
                p["route_template"].get("revisits_allowed") is not False):
            return ["POOL_MATRIX_ROUTE_INVALID"]
        if (p["permission_source"].get("enterprise_confirmed") is not False or
                p["permission_source"].get("kind") != "ASSUMED_RESEARCH_POLICY" or
                not _pooling_identifier(p["permission_source"].get("ref")) or p["scope"].get("mode") != "SIMULATION"):
            return ["POOL_MATRIX_SCHEMA_OR_SOURCE_INVALID"]
        if pooling_policy_hash(p) != p["content_hash"]:
            return ["POOL_MATRIX_HASH_MISMATCH"]
        if evaluation_context.get("mode") != "SIMULATION" or evaluation_context.get("scenario_id") not in p["scope"]["scenario_ids"]:
            return ["POOL_SCOPE_UNVERIFIED"]
        if evaluation_context.get("expected_permission_version") != p["permission_version"]:
            return ["POOL_VERSION_MISMATCH"]
        if evaluation_context.get("expected_content_hash") != p["content_hash"]:
            return ["POOL_VERSION_CONTENT_MISMATCH"]
        now = _pooling_time(evaluation_context["evaluated_at"])
        if not _pooling_time(p["valid_from"]) <= now < _pooling_time(p["valid_to"]) or now < _pooling_time(p["visible_at"]):
            return ["POOL_MATRIX_NOT_EFFECTIVE"]
        fields = ["order_id", "customer_id", "owner_id", "destination_id", "province_id", "lane_id", "unload_sequence"]
        if set(p["required_order_fields"]) != set(fields):
            return ["POOL_MATRIX_INCOMPLETE"]
        catalog = p["destination_catalog"]["nodes"]
        ids = [row["destination_id"] for row in catalog]
        if len(set(ids)) != len(ids) or not all(_pooling_identifier(row["province_id"]) and _pooling_identifier(row["destination_id"]) for row in catalog):
            return ["POOL_MATRIX_CATALOG_INVALID"]
        nodes = {row["destination_id"]: row["province_id"] for row in catalog}
        visits = p["route_template"]["ordered_nodes"]
        if len(visits) != len(set(visits)) or set(visits) != set(nodes):
            return ["POOL_MATRIX_ROUTE_INVALID"]
        if any(type(n) is not int or n < 1 for n in p["group_limits"].values()):
            return ["POOL_MATRIX_LIMIT_INVALID"]
        if set(p["group_limits"]) != {"max_customers", "max_owners", "max_provinces", "max_destinations"}:
            return ["POOL_MATRIX_INCOMPLETE"]
        for field in ("customer_id", "owner_id", "province_id", "destination_id"):
            if set(p["dimensions"][field]) != {"SAME", "CROSS"} or any(v not in {"ALLOW", "DENY"} for v in p["dimensions"][field].values()):
                return ["POOL_MATRIX_INCOMPLETE"]
    except (KeyError, TypeError, ValueError, AttributeError):
        return ["POOL_MATRIX_INVALID"]
    return []


def evaluate_pooling_permission(order_group, permission_matrix, *, evaluation_context):
    """Full-group business/identity/visit evidence; no geometry, IO or global clock."""
    p = permission_matrix if isinstance(permission_matrix, dict) else {}
    result = {"decision": "UNKNOWN", "business_decision": "UNKNOWN", "route_decision": "UNKNOWN",
              "reason_codes": [], "permission_version": p.get("permission_version"),
              "permission_id": p.get("permission_id"), "permission_source": p.get("permission_source"),
              "assumption_status": p.get("assumption_status"), "content_hash": p.get("content_hash"),
              "evaluated_orders": [], "evaluated_orders_hash": None,
              "violated_constraints": [], "missing_fields": [], "route_unload_sequence": {},
              "group_stats": {}, "schema": "pooling-permission-evaluation-v1", "classification": "ASSUMED_RESEARCH_EVALUATION"}

    def unknown(code):
        result["reason_codes"] = [code]
        return result

    policy_errors = validate_pooling_policy(permission_matrix, evaluation_context=evaluation_context)
    if policy_errors:
        return unknown(policy_errors[0])
    fields = ["order_id", "customer_id", "owner_id", "destination_id", "province_id", "lane_id", "unload_sequence", "identity_source", "assumption_status", "source_destination"]
    nodes = {row["destination_id"]: row["province_id"] for row in p["destination_catalog"]["nodes"]}
    visits = p["route_template"]["ordered_nodes"]
    if not isinstance(order_group, list) or not order_group or any(not isinstance(r, dict) for r in order_group):
        return unknown("POOL_GROUP_INVALID")
    try:
        pooling_facts_hash(order_group)
    except (TypeError, ValueError):
        return unknown("POOL_GROUP_INVALID")
    if any(not _pooling_identifier(r.get("order_id")) for r in order_group):
        return unknown("POOL_ORDER_ID_MISSING")
    if len({r["order_id"] for r in order_group}) != len(order_group):
        return unknown("POOL_DUPLICATE_ORDER")
    rows = [{key: row.get(key) for key in fields} for row in sorted(order_group, key=lambda r: r["order_id"])]
    result["evaluated_orders"] = rows
    result["evaluated_orders_hash"] = pooling_facts_hash(rows)
    known = {key: set() for key in ("customer_id", "owner_id", "province_id", "destination_id", "lane_id")}
    reasons, missing, denied = [], [], []
    business_unknown, route_unknown = False, False
    sequences = {}
    for row in rows:
        oid = row["order_id"]
        for key in fields[1:-1]:
            value = row[key]
            valid = (type(value) is int and value > 0 if key == "unload_sequence" else value == "ASSUMED" if key == "assumption_status" else _pooling_identifier(value))
            if not valid:
                missing.append({"order_id": oid, "field": key})
                if key == "unload_sequence":
                    route_unknown = True
                else:
                    business_unknown = True
                continue
            if key in known and key not in {"destination_id", "province_id"}:
                known[key].add(value)
        destination, province = row["destination_id"], row["province_id"]
        if _pooling_identifier(destination):
            if destination not in nodes:
                reasons.append("POOL_DESTINATION_UNMAPPED")
                business_unknown = route_unknown = True
            elif _pooling_identifier(province) and nodes[destination] != province:
                reasons.append("POOL_PROVINCE_DESTINATION_CONFLICT")
                business_unknown = route_unknown = True
            else:
                known["destination_id"].add(destination)
                if _pooling_identifier(province):
                    known["province_id"].add(province)
                seq = row["unload_sequence"]
                if type(seq) is int and seq > 0:
                    sequences.setdefault(destination, set()).add(seq)
        else:
            route_unknown = True
    result["missing_fields"] = sorted(missing, key=lambda r: (r["order_id"], r["field"]))
    if missing:
        reasons.append("POOL_FIELDS_MISSING_OR_INVALID")
    if not known["lane_id"].issubset(set(p["scope"]["lane_ids"])):
        return unknown("POOL_SCOPE_UNVERIFIED")
    for key in ("customer_id", "owner_id", "province_id", "destination_id"):
        values = known[key]
        relation = "CROSS" if len(values) > 1 else "SAME"
        # A known forbidden pair/subset is reliable even if another member has missing facts.
        if values and p["dimensions"][key][relation] == "DENY":
            denied.append({"code": "POOL_" + key.removesuffix("_id").upper() + "_CROSS_DENIED",
                           "constraint": key, "known_distinct": len(values)})
    limit_fields = {"max_customers": "customer_id", "max_owners": "owner_id",
                    "max_provinces": "province_id", "max_destinations": "destination_id"}
    for limit, field in limit_fields.items():
        result["group_stats"][limit.removeprefix("max_")] = len(known[field])
        if len(known[field]) > p["group_limits"][limit]:
            denied.append({"code": "POOL_" + limit.removeprefix("max_").upper() + "_LIMIT",
                           "constraint": limit, "actual_known_lower_bound": len(known[field]), "maximum": p["group_limits"][limit]})
    if len(known["lane_id"]) > 1:
        denied.append({"code": "POOL_LANE_CROSS_DENIED", "constraint": "same_lane"})
    selected_visits = [node for node in visits if node in known["destination_id"]]
    if any(len(values) != 1 for values in sequences.values()) or len(sequences) != len(known["destination_id"]):
        route_unknown = True
        reasons.append("POOL_UNLOAD_SEQUENCE_UNVERIFIED")
    if not route_unknown:
        ranks = [next(iter(sequences[node])) for node in selected_visits]
        if len(set(ranks)) != len(ranks) or ranks != sorted(ranks):
            route_unknown = True
            reasons.append("POOL_UNLOAD_SEQUENCE_CONFLICT")
    result["business_decision"] = "DENY" if denied else "UNKNOWN" if business_unknown else "ALLOW"
    result["route_decision"] = "UNKNOWN" if route_unknown else "ALLOW"
    result["decision"] = "DENY" if denied else "UNKNOWN" if business_unknown or route_unknown else "ALLOW"
    result["violated_constraints"] = sorted(denied, key=lambda r: (r["code"], r["constraint"]))
    reasons.extend(row["code"] for row in denied)
    if route_unknown and not any(code.startswith("POOL_UNLOAD") for code in reasons):
        reasons.append("POOL_UNLOAD_SEQUENCE_UNVERIFIED")
    if result["decision"] == "ALLOW":
        reasons.append("POOL_ALLOW")
    result["reason_codes"] = sorted(set(reasons))
    if not route_unknown:
        result["route_unload_sequence"] = {node: index for index, node in enumerate(selected_visits, 1)}
    return result


def pooling_destination_provinces(state):
    active = state.get("active_pooling_policy") or {}
    matrix = state.get("pooling_policy_snapshots", {}).get(active.get("permission_version"))
    catalog = matrix.get("destination_catalog", {}).get("nodes", []) if isinstance(matrix, dict) else []
    return {row["destination_id"]: row["province_id"] for row in catalog
            if isinstance(row, dict) and isinstance(row.get("destination_id"), str) and isinstance(row.get("province_id"), str)}


def evaluate_inventory_pooling(state, order_ids, *, evaluated_at, scenario_id):
    """Build explicit order views from one supplied aggregate, without IO."""
    active = state.get("active_pooling_policy") or {}
    matrix = state.get("pooling_policy_snapshots", {}).get(active.get("permission_version"))
    provinces = pooling_destination_provinces(state)
    rows = []
    for oid in order_ids:
        order = state.get("orders", {}).get(oid, {})
        rows.append({"order_id": oid, "customer_id": order.get("customer_id"),
                     "owner_id": order.get("owner"), "destination_id": order.get("destination_id"),
                     "province_id": provinces.get(order.get("destination_id")), "lane_id": order.get("lane"),
                     "unload_sequence": order.get("unload_seq"), "identity_source": order.get("identity_source"),
                     "assumption_status": order.get("assumption_status"), "source_destination": order.get("destination")})
    result = evaluate_pooling_permission(rows, matrix, evaluation_context={
        "mode": active.get("mode"), "scenario_id": scenario_id, "evaluated_at": evaluated_at,
        "expected_permission_version": active.get("permission_version"), "expected_content_hash": active.get("content_hash")})
    result.update(policy_ref=dict(active), evaluated_at=evaluated_at, scenario_id=scenario_id)
    result["search_scope_allowed"] = (result["decision"] == "ALLOW" and
                                       result["group_stats"].get("provinces") == 1)
    return result


def verify_pooling_evidence(state, order_ids, evidence, *, evaluated_at, scenario_id):
    """Re-evaluate a saved group under the current active policy and facts."""
    if not isinstance(evidence, dict) or evidence.get("decision") != "ALLOW":
        return {"valid": False, "reason": "POOL_PERMISSION_EVIDENCE_MISSING"}
    if evidence.get("policy_ref") != state.get("active_pooling_policy"):
        return {"valid": False, "reason": "POOL_POLICY_CHANGED_REPLAN_REQUIRED"}
    reference = evidence["policy_ref"]
    if evidence.get("permission_version") != reference.get("permission_version") or evidence.get("content_hash") != reference.get("content_hash"):
        return {"valid": False, "reason": "POOL_POLICY_CHANGED_REPLAN_REQUIRED"}
    try:
        if pooling_facts_hash(evidence.get("evaluated_orders")) != evidence.get("evaluated_orders_hash"):
            return {"valid": False, "reason": "POOL_MEMBERS_CHANGED_REPLAN_REQUIRED"}
    except (TypeError, ValueError):
        return {"valid": False, "reason": "POOL_MEMBERS_CHANGED_REPLAN_REQUIRED"}
    current = evaluate_inventory_pooling(state, order_ids, evaluated_at=evaluated_at, scenario_id=scenario_id)
    if current["evaluated_orders_hash"] is None:
        return {"valid": False, "reason": "POOL_PERMISSION_NOT_ALLOW", "evaluation": current}
    if (evidence.get("evaluated_orders_hash") != current["evaluated_orders_hash"] or
            evidence.get("scenario_id") != scenario_id or evidence.get("route_unload_sequence") != current["route_unload_sequence"]):
        return {"valid": False, "reason": "POOL_MEMBERS_CHANGED_REPLAN_REQUIRED", "evaluation": current}
    if current["decision"] != "ALLOW" or not current["search_scope_allowed"]:
        return {"valid": False, "reason": "POOL_PERMISSION_NOT_ALLOW", "evaluation": current}
    return {"valid": True, "evaluation": current}
