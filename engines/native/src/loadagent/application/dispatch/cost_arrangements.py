"""Finite full-cycle inventory arrangements for RollingDispatchAdvisor COST-01.

This generates assignments and times, using the existing geometry validator,
resource projection and obligation evaluator. It owns no execution state.
"""

from copy import deepcopy
from datetime import timedelta
import inspect
from itertools import combinations
import math
from time import monotonic

from src.loadagent.domain.inventory import InventoryError, digest, outbound_manifest, require
from src.loadagent.domain.cost_decision import at, liability_for_trip
from src.loadagent.domain.business_contract import evaluate_inventory_pooling, pooling_destination_provinces
from src.loadagent.application.realtime.calendar_resources import (
    next_operation_resource_start, normalize_resource_profile, normalize_resource_windows,
)


_RULE_STATUS_CATEGORY = {
    "fail": "failed",
    "manual_review": "review",
    "warn": "warn",
    "info": "info",
    "report_only": "info",
    "pass": "pass",
}
_RULE_STATUS_SEVERITY = {
    "fail": "high",
    "manual_review": "review",
    "warn": "medium",
    "info": "info",
    "report_only": "info",
    "pass": "none",
}
_RULE_ADMISSION_SCHEMA = "loadagent-rule-admission-v1"


def _rule_reason(check):
    """Existing violation text, never invented."""
    violations = check.get("violations") or []
    if violations and isinstance(violations[0], dict):
        first = violations[0]
        return first.get("problem") or first.get("reason") or first.get("suggestion")
    return None


def summarize_rule_admission(checks):
    """Structured observational record of one trip's existing rule checks.

    Observation only: callers must not use this for candidate filtering,
    ordering, economic-winner selection, vehicle choice, cost or acceptance.
    """
    counts = {"failed": 0, "review": 0, "warn": 0, "info": 0, "pass": 0}
    rules = []
    for check in list(checks or []):
        status = str(check.get("status") or "")
        category = _RULE_STATUS_CATEGORY.get(status, "info")
        counts[category] += 1
        rules.append({
            "rule_id": check.get("rule_id"),
            "status": status,
            "category": category,
            "severity": _RULE_STATUS_SEVERITY.get(status, "info"),
            "message": check.get("message"),
            "reason": _rule_reason(check),
            "violations_count": len(check.get("violations") or []),
            "source": check.get("source"),
        })
    if counts["failed"]:
        level = "BLOCKED"
    elif counts["review"]:
        level = "REVIEW_REQUIRED"
    elif counts["warn"]:
        level = "WARN_ONLY"
    else:
        level = "CLEAR"
    return {"schema": _RULE_ADMISSION_SCHEMA, "admission_level": level,
            "counts": counts, "rules": rules}


def _combine_rule_admission(priced):
    """Candidate-level observation: aggregate of the same per-trip records."""
    counts = {"failed": 0, "review": 0, "warn": 0, "info": 0, "pass": 0}
    trips, rules = [], []
    for index, trip in enumerate(priced):
        admission = trip.get("rule_admission") or summarize_rule_admission(trip.get("checks"))
        for key in counts:
            counts[key] += admission["counts"].get(key, 0)
        trips.append({"trip_index": index, "trip_id": trip.get("trip_id"),
                      "admission_level": admission["admission_level"],
                      "counts": dict(admission["counts"])})
        for rule in admission["rules"]:
            rules.append({**rule, "trip_index": index})
    if counts["failed"]:
        level = "BLOCKED"
    elif counts["review"]:
        level = "REVIEW_REQUIRED"
    elif counts["warn"]:
        level = "WARN_ONLY"
    else:
        level = "CLEAR"
    return {"schema": _RULE_ADMISSION_SCHEMA, "admission_level": level,
            "counts": counts, "trips": trips, "rules": rules}


def build_arrangements(*, snapshot, request, verify_layout, geometry_time_budget_seconds=None):
    started = monotonic()
    req = deepcopy(request)
    now, horizon = at(req["observed_at"]), at(req["horizon_end"])
    require(now < horizon, "INVALID_HORIZON")
    profile = req["profile"]
    require(profile["schema"] == "loadagent-cost-profile-v1" and profile["status"] == "ACTIVE"
            and profile["basis_ref"] and profile["version"] and profile["evidence"] in
            {"SCENARIO_DESIGN", "CONTRACT_CONFIRMED"}, "COST_PROFILE_REQUIRED")
    require(profile["currency"] == "CNY" and type(profile["free_wait_seconds"]) is int
            and profile["free_wait_seconds"] >= 0, "COST_UNIT_INVALID")
    require(type(profile["general_review_seconds"]) is int and 0 < profile["general_review_seconds"] <= 3600,
            "REVIEW_INTERVAL_INVALID")
    rate = profile["wait_rate_cents_per_hour"]
    require(rate is None or type(rate) is int and rate >= 0, "WAIT_RATE_INVALID")
    limits = profile["limits"]
    require(isinstance(profile["wait_horizons_minutes"], list) and
            profile["wait_horizons_minutes"] and all(type(m) is int and 0 <= m <= 60
            for m in profile["wait_horizons_minutes"]), "WAIT_HORIZON_INVALID")
    for key, cap in (("orders", 6), ("vehicles", 6), ("candidates", 512), ("states", 30000), ("seconds", 60)):
        require(type(limits[key]) is int and 0 < limits[key] <= cap, "SEARCH_LIMIT_INVALID", key)
    requested = req["order_ids"]
    require(requested and len(set(requested)) == len(requested) and
            all(i in snapshot["orders"] for i in requested), "SERVICE_SET_INVALID")
    protected = sorted(i for i in requested if snapshot["orders"][i]["status"] in {"LOCKED", "DEPARTED"})
    pending = sorted(set(requested) - set(protected))
    require(pending and len(pending) <= limits["orders"], "ORDER_SEARCH_LIMIT")
    require(all(snapshot["orders"][i]["status"] in {"OPEN", "RESERVED"} for i in pending), "ORDER_NOT_OPEN")
    lanes = {snapshot["orders"][i]["lane"] for i in pending}
    require(len(lanes) == 1, "INCOMPATIBLE_LANES")
    lane = next(iter(lanes))
    deadlines = req["deadlines"]
    pooling = {"schema": "cost-pooling-v1", "policy_ref": deepcopy(snapshot.get("active_pooling_policy")),
               "search_scope": "SAME_PROVINCE_SAME_LANE",
               "decision_counts": {"ALLOW": 0, "DENY": 0, "UNKNOWN": 0, "OUTSIDE_SCOPE": 0},
               "evaluations": [], "evaluations_truncated": False}
    common = {"schema": "loadagent-cost-advice-v1", "request": req, "pooling": pooling,
        "snapshot_revision": snapshot["revision"], "service_set": pending, "protected_orders": protected,
        "scenario_id": req["scenario_id"], "horizon_end": horizon.isoformat(),
        "observed_at": now.isoformat(), "candidates": [], "rejections": [],
        "recommendation": None, "economic_winner": None}
    if profile.get("obligation_scope") != "NEW_ACCEPTED_TRIPS" or not profile.get("obligation_scope_evidence"):
        return {**common, "status": "INCOMPLETE_COST", "missing_cost_basis": [
            {"item": "vehicle_obligation_scope", "reason": "EXISTING_OR_UNUSED_VEHICLE_LIABILITY_NEEDS_EXPLICIT_TERMS"}]}
    if any(deadlines.get(i) is None for i in pending):
        return {**common, "status": "SERVICE_DEADLINE_UNKNOWN", "affected_orders": [i for i in pending if deadlines.get(i) is None]}
    order_data, missing = {}, []
    forecast_map = {r["order_id"]: r for r in req.get("forecasts", []) if at(r["visible_at"]) <= now}
    for oid in pending:
        order = snapshot["orders"][oid]
        try:
            m = outbound_manifest(snapshot, [oid])
            cargos = m["cargo"]
            event_times = req["actual_ready_at"]
            ready = at(event_times[oid])
            require(ready <= now, "FUTURE_FACT_NOT_ALLOWED")
            arrivals = [at(snapshot["stocks"][t["stock_id"]]["received_at"])
                        for c in cargos for t in c["trace"]]
            arrival = min(arrivals)
            actual = True
        except InventoryError as exc:
            if exc.code == "FUTURE_FACT_NOT_ALLOWED":
                raise
            f = forecast_map.get(oid)
            # Existing bad quality/differences cannot be papered over by a forecast.
            active_hus = [h for h in snapshot["hus"].values() if h["active"] and h["order_id"] == oid]
            if not f or order["differences"] or any(h["quality"] != "RELEASED" for h in active_hus):
                missing.append({"order_id": oid, "reason": exc.code})
                continue
            require(f.get("basis_ref") and f.get("cargo"), "FORECAST_BASIS_REQUIRED")
            ready, arrival = at(f["ready_at"]), at(f["arrival_at"])
            if ready <= now:
                missing.append({"order_id": oid, "reason": "EXPECTED_READINESS_NOT_CONFIRMED"})
                continue
            require(arrival <= ready, "FORECAST_TIME_INVALID")
            cargos = []
            for c in f["cargo"]:
                from src.loadagent.domain.inventory import _geometry
                geometry = _geometry(c["geometry"])
                cargos.append({**geometry, "cargo_id": c["hu_id"], "order_id": oid,
                    "lane": lane, "destination": order["destination"], "unload_seq": order["unload_seq"],
                    "quantity": 1, "trace": [], "parents": [], "forecast_ref": f["basis_ref"]})
            actual = False
        order_data[oid] = {"cargo": cargos, "ready": ready, "arrival": arrival,
                           "actual": actual, "deadline": at(deadlines[oid])}
    if missing:
        return {**common, "status": "READINESS_UNKNOWN", "affected_orders": missing}
    common["ready_order_ids"] = sorted(i for i in order_data if order_data[i]["actual"])
    require(len({c["cargo_id"] for o in order_data.values() for c in o["cargo"]}) ==
            sum(len(o["cargo"]) for o in order_data.values()), "DUPLICATE_HU_ID")
    unavailable = {vid for s in snapshot["shipments"].values() if s["status"] in {"LOCKED", "DEPARTED"}
                   for vid in s["vehicle_ids"]}
    vehicles = [v for v in req["vehicles"] if v["vehicle_id"] not in unavailable]
    if not vehicles:
        return {**common, "status": "NO_FEASIBLE_ARRANGEMENT", "affected_orders": pending,
                "resource_gaps": [{"resource": "VEHICLE", "reason": "NO_AVAILABLE_VEHICLE"}]}
    require(0 < len(vehicles) <= limits["vehicles"] and
            len({v["vehicle_id"] for v in vehicles}) == len(vehicles), "VEHICLE_SEARCH_LIMIT")
    for v in vehicles:
        require(all(type(v[k]) in (int, float) and math.isfinite(v[k]) and v[k] > 0 for k in
                    ("inner_length_cm", "inner_width_cm", "inner_height_cm", "max_weight_kg")),
                "VEHICLE_SPEC_INVALID")
        require(at(v["window_start"]) < at(v["window_end"]), "VEHICLE_WINDOW_INVALID")
        fact = snapshot.get("vehicle_facts", {}).get(v["vehicle_id"])
        if v.get("arrived_at"):
            require(fact is not None and at(fact["arrived_at"]) == at(v["arrived_at"]), "VEHICLE_ARRIVAL_UNCONFIRMED")
        if fact:
            v["arrived_at"] = fact["arrived_at"]
            v["arrival_source_ref"] = fact["source_ref"]
        require(v["quote_cents"] is None or type(v["quote_cents"]) is int and v["quote_cents"] >= 0,
                "VEHICLE_QUOTE_INVALID")
        require(v.get("quote_ref") and v.get("payee") and v["charge_start_kind"] in
                {"VEHICLE_ARRIVED", "VEHICLE_COMMITTED", "BILLING_STARTED"}, "VEHICLE_TERMS_REQUIRED")
        if v["charge_start_kind"] == "BILLING_STARTED":
            require(v.get("charge_start_at") is not None, "BILLING_START_REQUIRED")
    all_cargo = [c for order in order_data.values() for c in order["cargo"]]
    total_weight = sum(float(c["weight_kg"]) for c in all_cargo)
    total_volume = sum(float(c["length_cm"]) * float(c["width_cm"]) * float(c["height_cm"]) for c in all_cargo)
    fleet_weight = sum(float(v["max_weight_kg"]) for v in vehicles)
    fleet_volume = sum(float(v["inner_length_cm"]) * float(v["inner_width_cm"]) * float(v["inner_height_cm"]) for v in vehicles)
    if total_weight > fleet_weight + 1e-6 or total_volume > fleet_volume + 1e-6:
        return {**common, "status": "NO_FEASIBLE_ARRANGEMENT", "affected_orders": pending,
                "resource_gaps": [{"resource": "FLEET_CAPACITY", "reason": "NECESSARY_CAPACITY_FAILED",
                    "required_kg": total_weight, "available_kg": fleet_weight,
                    "required_cm3": total_volume, "available_cm3": fleet_volume}]}
    operations = deepcopy(req["operations"])
    require(type(operations["load_seconds_per_hu"]) is int and operations["load_seconds_per_hu"] > 0
            and type(operations["departure_seconds"]) is int and operations["departure_seconds"] >= 0,
            "OPERATION_TIMING_REQUIRED")
    impossible = [i for i, data in order_data.items() if max(now, data["ready"]) + timedelta(
        seconds=len(data["cargo"]) * operations["load_seconds_per_hu"] + operations["departure_seconds"])
        > min(horizon, data["deadline"])]
    if impossible:
        return {**common, "status": "NO_FEASIBLE_ARRANGEMENT", "affected_orders": impossible,
                "rejections": [{"order_ids": [i], "vehicle_id": "ALL",
                                "reason": "SERVICE_OR_WINDOW_CUTOFF"} for i in impossible]}
    settings = {"resource_windows": normalize_resource_windows(operations["resource_windows"])}
    if operations.get("resource_profile") is None:
        return {**common, "status": "RESOURCE_UNKNOWN", "affected_orders": pending,
                "resource_gaps": [{"resource": "LABOR_EQUIPMENT_POOLS", "reason": "RESOURCE_PROFILE_REQUIRED"}]}
    settings["resource_profile"] = normalize_resource_profile(operations["resource_profile"])
    # Existing protected reservations are projected conservatively; unknown
    # releases remain occupied instead of guessing a future release time.
    reserved_until = now
    unknown_releases = []
    for s in snapshot["shipments"].values():
        if s["status"] in {"LOCKED", "DEPARTED"}:
            record = s.get("cost_record")
            if record is None:
                reserved_until = horizon
                unknown_releases.append(s["shipment_id"])
            else:
                actual = record.get("actual")
                releases = [t["events"].get("VEHICLE_RELEASED") for t in actual["trips"]] if actual else []
                reserved_until = max(reserved_until, max(map(at, releases)) if releases and all(releases)
                                     else horizon)
                if not releases or not all(releases):
                    unknown_releases.append(s["shipment_id"])
    if unknown_releases:
        return {**common, "status": "SEARCH_UNKNOWN", "affected_orders": pending,
                "resource_gaps": [{"resource": "OUTBOUND_WORK_AREA", "reason": "RESOURCE_RELEASE_UNCONFIRMED",
                                   "shipment_ids": unknown_releases}]}
    geometry_cache = {}
    rejections, completed = [], []
    states, truncated, timeout = 0, False, False
    geometry_attempts = 0
    geometry_seconds = 0.0
    geometry_timeouts = 0
    geometry_outcome_counts = {}
    rejections_total = 0
    reason_counts = {}
    truncation_reason = None
    geometry_call_log = []
    destination_provinces = pooling_destination_provinces(snapshot)
    permission_cache = {}  # One frozen snapshot/policy/context per search.
    try:
        geometry_budget_supported = "geometry_time_budget_seconds" in inspect.signature(verify_layout).parameters
    except (TypeError, ValueError):
        geometry_budget_supported = False
    deadline = started + limits["seconds"]

    def over_budget():
        """True once the declared monotonic search budget is exhausted."""
        nonlocal timeout
        if monotonic() >= deadline:
            timeout = True
            return True
        return False

    def reject(reason, group, vid):
        nonlocal rejections_total
        rejections_total += 1
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
        if len(rejections) < 512:
            rejections.append({"reason": reason, "order_ids": list(group), "vehicle_id": vid})

    def visit(remaining, available, cursor, trips):
        nonlocal states, truncated, timeout, truncation_reason
        nonlocal geometry_attempts, geometry_seconds, geometry_timeouts
        states += 1
        if over_budget():
            return
        if states > limits["states"] or len(completed) >= limits["candidates"]:
            if truncation_reason is None:
                truncation_reason = ("CANDIDATES" if len(completed) >= limits["candidates"]
                                     else "STATES")
            truncated = True
            return
        if not remaining:
            if over_budget():
                return
            cid = "COST-" + digest(trips)[:18]
            priced = []
            for index, trip in enumerate(trips):
                trip = {**trip, "trip_id": f"{cid}/T{index + 1}",
                        "rule_admission": summarize_rule_admission(trip.get("checks"))}
                ledger = liability_for_trip(trip, profile, scenario_id=req["scenario_id"],
                    deadline_map={i: deadlines[i] for i in trip["order_ids"]},
                    observed_at=now.isoformat(), horizon_end=horizon.isoformat())
                priced.append({**trip, "cost_record": ledger})
            incomplete = any(t["cost_record"]["increment_cents"] is None for t in priced)
            amounts = [t["cost_record"]["increment_cents"] for t in priced]
            first = priced[0]
            completed.append({"rule_admission": _combine_rule_admission(priced), "id": cid, "trips": priced, "status": "INCOMPLETE_COST" if incomplete else "FEASIBLE",
                "increment_cents": None if incomplete else sum(amounts),
                "known_increment_cents": sum(t["cost_record"]["predicted"]["known_payable_cents"] -
                    t["cost_record"]["baseline"]["known_payable_cents"] for t in priced),
                "remaining_orders": [], "service_set": pending,
                "action": "START" if at(first["start_at"]) == now and first["all_actual"] else "WAIT",
                "predicted_vehicle_wait_seconds": sum(max(0, (at(t["start_at"]) - at(t["arrival_at"])).total_seconds()) for t in priced),
                "order_residence_seconds": {i: (at(t["departure_at"]) - order_data[i]["arrival"]).total_seconds()
                                            for t in priced for i in t["order_ids"]},
                    "order_ready_wait_seconds": {i: max(0, (at(t["start_at"]) - order_data[i]["ready"]).total_seconds())
                                                 for t in priced for i in t["order_ids"]}})
            return
        if not available:
            return
        groups = [g for size in range(len(remaining), 0, -1) for g in combinations(remaining, size)]
        for group in groups:
            if over_budget():
                return
            provinces = {destination_provinces.get(snapshot["orders"][oid].get("destination_id")) for oid in group}
            if len(provinces - {None}) > 1:
                pooling["decision_counts"]["OUTSIDE_SCOPE"] += 1
                reject("POOL_OUTSIDE_FIRST_RELEASE_SCOPE", group, None)
                continue
            if group not in permission_cache:
                permission_cache[group] = evaluate_inventory_pooling(snapshot, group, evaluated_at=now.isoformat(), scenario_id=req["scenario_id"])
            permission = permission_cache[group]
            pooling["decision_counts"][permission["decision"]] += 1
            if len(pooling["evaluations"]) < 512:
                pooling["evaluations"].append(permission)
            else:
                pooling["evaluations_truncated"] = True
            if permission["decision"] != "ALLOW":
                reject("POOL_PERMISSION_DENIED" if permission["decision"] == "DENY" else "POOL_PERMISSION_UNKNOWN", group, None)
                continue
            if not permission["search_scope_allowed"]:
                pooling["decision_counts"]["OUTSIDE_SCOPE"] += 1
                reject("POOL_OUTSIDE_FIRST_RELEASE_SCOPE", group, None)
                continue
            # Preserve original order.destination; geometry uses the explicitly
            # declared canonical node so two aliases at one stop are not ambiguous.
            node_by_order = {row["order_id"]: row["destination_id"] for row in permission["evaluated_orders"]}
            cargo = [{**c, "destination": node_by_order[i], "actual_destination": node_by_order[i]}
                     for i in group for c in order_data[i]["cargo"]]
            load = len(cargo) * operations["load_seconds_per_hu"]
            post = operations["departure_seconds"]
            for v in available:
                if over_budget():
                    return
                arrival = at(v.get("arrived_at") or v["expected_arrival_at"])
                if v.get("arrived_at"):
                    require(arrival <= now, "FUTURE_VEHICLE_FACT")
                else:
                    require(at(v["forecast_visible_at"]) <= now and arrival >= now,
                            "VEHICLE_FORECAST_NOT_VISIBLE")
                ready = max(order_data[i]["ready"] for i in group)
                begin = max(cursor, ready, arrival, at(v["window_start"]), reserved_until)
                if begin + timedelta(seconds=load+post) > min(horizon, at(v["window_end"]),
                                                              *(order_data[i]["deadline"] for i in group)):
                    reject("SERVICE_OR_WINDOW_CUTOFF", group, v["vehicle_id"])
                    continue
                key = (group, v["vehicle_id"])
                if key not in geometry_cache:
                    if over_budget():
                        return
                    remaining_before = deadline - monotonic()
                    if remaining_before <= 0:
                        timeout = True
                        return
                    effective = (None if geometry_time_budget_seconds is None else
                                 min(float(geometry_time_budget_seconds), remaining_before))
                    if effective is not None and effective <= 0:
                        timeout = True
                        return
                    geometry_attempts += 1
                    geometry_call_started = monotonic()
                    call_index = len(geometry_call_log) + 1
                    outcome = "UNKNOWN"
                    solver_status = None
                    budget_applied = bool(effective is not None and geometry_budget_supported)
                    try:
                        if budget_applied:
                            solved = verify_layout({"order_ids": list(group), "cargo": cargo}, [v],
                                                   geometry_time_budget_seconds=effective)
                        else:
                            solved = verify_layout({"order_ids": list(group), "cargo": cargo}, [v])
                        result = solved["result"]
                        require(not result.get("time_budget_exhausted"), "GEOMETRY_SEARCH_TIMEOUT")
                        geometry_cache[key] = {"placements": solved["placements"],
                            "checks": solved["checks"], "solver_status": result["status"]}
                        solver_status = result["status"]
                        outcome = "SUCCESS"
                        geometry_outcome_counts["SUCCESS"] = geometry_outcome_counts.get("SUCCESS", 0) + 1
                    except InventoryError as exc:
                        # COMPUTE_BUSY is transient lock contention: never cache it as a
                        # definitive geometry result, so a later encounter can retry.
                        if exc.code != "COMPUTE_BUSY":
                            geometry_cache[key] = {"reason": exc.code}
                        outcome = exc.code
                        geometry_outcome_counts[exc.code] = geometry_outcome_counts.get(exc.code, 0) + 1
                        if exc.code == "GEOMETRY_SEARCH_TIMEOUT":
                            geometry_timeouts += 1
                    finally:
                        actual_seconds = monotonic() - geometry_call_started
                        geometry_seconds += actual_seconds
                        geometry_call_log.append({
                            "call_index": call_index,
                            "order_ids": list(group),
                            "vehicle_id": v["vehicle_id"],
                            "geometry_budget_seconds": geometry_time_budget_seconds,
                            "geometry_remaining_before_seconds": max(0.0, remaining_before),
                            "geometry_effective_budget_seconds": effective,
                            "geometry_actual_seconds": actual_seconds,
                            "geometry_budget_overrun_seconds": (None if effective is None else
                                                                max(0.0, actual_seconds - effective)),
                            "geometry_outcome": outcome,
                            "solver_status": solver_status,
                            "budget_applied": budget_applied,
                        })
                        if monotonic() >= deadline:
                            timeout = True
                geometry = geometry_cache.get(key)
                if geometry is None:
                    reject("COMPUTE_BUSY", group, v["vehicle_id"])
                    continue
                if "reason" in geometry:
                    reject(geometry["reason"], group, v["vehicle_id"])
                    continue
                time_options = {begin}
                if not trips:
                    time_options.update(max(begin, now + timedelta(minutes=m)) for m in profile["wait_horizons_minutes"])
                for time_option in sorted(time_options):
                    if over_budget():
                        return
                    start = next_operation_resource_start({"settings": settings, "vehicles": []},
                        lane, max(begin, time_option), load, post)
                    if start is None:
                        reject("RESOURCE_GAP", group, v["vehicle_id"])
                        continue
                    end, departure = start + timedelta(seconds=load), start + timedelta(seconds=load + post)
                    if departure > min(horizon, at(v["window_end"]), *(order_data[i]["deadline"] for i in group)):
                        reject("SERVICE_OR_WINDOW_CUTOFF", group, v["vehicle_id"])
                        continue
                    charge = arrival if v["charge_start_kind"] == "VEHICLE_ARRIVED" else (
                        start if v["charge_start_kind"] == "VEHICLE_COMMITTED" else at(v["charge_start_at"]))
                    latest = min(order_data[i]["deadline"] for i in group) - timedelta(seconds=load + post)
                    trip = {"order_ids": list(group), "orders": {i: [c["cargo_id"] for c in order_data[i]["cargo"]] for i in group},
                        "hu_ids": [c["cargo_id"] for c in cargo], "vehicle_id": v["vehicle_id"], "vehicle": v,
                        "lane": lane, "destinations": sorted({c["destination"] for c in cargo}),
                        "quote_cents": v["quote_cents"], "quote_ref": v["quote_ref"], "payee": v["payee"],
                        "arrival_at": arrival.isoformat(), "charge_start_at": charge.isoformat(),
                        "commit_at": start.isoformat(), "ready_at": {i: order_data[i]["ready"].isoformat() for i in group},
                        "cargo_arrival_at": {i: order_data[i]["arrival"].isoformat() for i in group},
                        "all_actual": all(order_data[i]["actual"] for i in group) and bool(v.get("arrived_at")),
                        "start_at": start.isoformat(), "end_at": end.isoformat(), "departure_at": departure.isoformat(),
                        "latest_start_at": latest.isoformat(), "resource_interval": [start.isoformat(), departure.isoformat()],
                        "resource_settings": settings, "service_status": "ON_TIME",
                        "remaining_order_ids": sorted(set(remaining) - set(group)),
                        "permission_evaluation": permission, **geometry}
                    visit(tuple(i for i in remaining if i not in group),
                          [vehicle for vehicle in available if vehicle["vehicle_id"] != v["vehicle_id"]], departure, trips + [trip])
                    if timeout or truncated:
                        return
    visit(tuple(pending), vehicles, now, [])
    completed.sort(key=lambda c: (c["increment_cents"] is None,
                                 c["increment_cents"] or 0, len(c["trips"]), c["predicted_vehicle_wait_seconds"], c["id"]))
    uncertain = any(c["status"] == "INCOMPLETE_COST" for c in completed)
    permission_filtered = any(reason.startswith("POOL_") for reason in reason_counts)
    pooling["DENIED"] = pooling["decision_counts"]["DENY"] > 0
    pooling["UNKNOWN"] = pooling["decision_counts"]["UNKNOWN"] > 0
    pooling["physical_search_skipped_for_filtered_groups"] = permission_filtered
    # Classify from all reasons; rejections contains only a bounded diagnostic sample.
    status = "INCOMPLETE_COST" if uncertain else "ADVICE_READY" if completed else (
             "SEARCH_TIMEOUT" if timeout else "SEARCH_UNKNOWN" if truncated or permission_filtered or
             any(reason in {"GEOMETRY_SEARCH_TIMEOUT", "SOLVER_INCOMPLETE", "COMPUTE_BUSY",
                                   "SOLVER_NOT_SAFE", "SOLVER_SPLIT_ORDER", "SOLVER_UNKNOWN_VEHICLE"}
                 for reason in reason_counts) else "NO_FEASIBLE_ARRANGEMENT")
    winner = completed[0] if status == "ADVICE_READY" else None
    immediate = next((c for c in completed if c["action"] == "START" and c["status"] == "FEASIBLE"), None)
    if winner:
        first = winner["trips"][0]
        review = min(at(first["start_at"]), now + timedelta(minutes=15), at(first["latest_start_at"]))
        winner["wait"] = {"wait_reason": "联合集货、车辆与资源窗口的完整周期费用比较",
            "wait_objects": first["order_ids"], "review_at": review.isoformat(),
            "latest_start_at": first["latest_start_at"],
            "predicted_new_occupancy": {
                "vehicle_site_wait_seconds": max(0, (at(first["start_at"]) - max(now, at(first["arrival_at"]))).total_seconds()),
                "vehicle_commit_seconds": max(0, (at(first["departure_at"]) - max(now, at(first["commit_at"]))).total_seconds()),
                "cargo_before_loading_wait_seconds": {i: max(0, (at(first["start_at"]) - max(now, order_data[i]["ready"])).total_seconds())
                                                       for i in first["order_ids"]},
                "hu_count": len(first["hu_ids"])},
            "expected_cost_delta": None if not immediate else winner["increment_cents"] - immediate["increment_cents"]}
    resource_use = []
    for pool in (settings.get("resource_profile") or {}).get("pools", []):
        capacity = pool["capacity"] * sum(max(0, (min(horizon, at(w["end"])) -
                            max(now, at(w["start"]))).total_seconds()) for w in pool["windows"])
        work, bound = 0, 0
        if winner:
            requirement = next((r for r in settings["resource_profile"]["requirements"][lane]
                                if r["pool_id"] == pool["id"]), None)
            if requirement:
                for t in winner["trips"]:
                    work += requirement["units"] * (at(t["end_at"]) - at(t["start_at"])).total_seconds()
                    if requirement["release_at"] == "VEHICLE_DEPARTED":
                        bound += requirement["units"] * (at(t["departure_at"]) - at(t["end_at"])).total_seconds()
        resource_use.append({"pool_id": pool["id"], "capacity_unit_seconds": capacity,
            "work_unit_seconds": work, "bound_idle_unit_seconds": bound,
            "general_idle_unit_seconds": max(0, capacity - work - bound),
            "unclassified_unit_seconds": 0, "period_supply_cost_cents": None,
            "allocation_cents": None, "missing": "同期付薪/供给期间成本待补；用量独立列示"})
    elapsed_seconds = monotonic() - started
    return {**common, "status": status, "candidates": completed, "rejections": rejections,
        "recommendation": winner, "economic_winner": None if not winner else winner["id"],
        "search": {"states": states, "candidate_count": len(completed), "geometry_calls": len(geometry_cache),
            "seconds": elapsed_seconds, "budget_used_seconds": elapsed_seconds,
            "budget_overrun_seconds": max(0.0, elapsed_seconds - limits["seconds"]),
            "time_budget_seconds": limits["seconds"],
            "geometry_time_budget_seconds": geometry_time_budget_seconds,
            "geometry_time_budget_source": "CALLER" if geometry_time_budget_seconds is not None else "NOT_SUPPLIED",
            "budget_limits": {"orders": limits["orders"], "vehicles": limits["vehicles"],
                "candidates": limits["candidates"], "states": limits["states"],
                "time_seconds": limits["seconds"]},
            "truncation_reason": truncation_reason,
            "geometry_attempts": geometry_attempts, "geometry_seconds": geometry_seconds,
            "geometry_timeouts": geometry_timeouts,
            "geometry_outcome_counts": geometry_outcome_counts,
            "geometry_call_log": geometry_call_log,
            "geometry_budget_applied_calls": sum(1 for row in geometry_call_log if row["budget_applied"]),
            "geometry_budget_unapplied_calls": sum(1 for row in geometry_call_log if not row["budget_applied"]),
            "rejections_total": rejections_total,
            "rejections_truncated": rejections_total > len(rejections),
            "reason_counts": reason_counts,
            "truncated": truncated, "timeout": timeout,
            "scope": "GENERATED_FULL_SERVICE_ARRANGEMENTS", "solver_status": "SEARCH_TIMEOUT" if timeout else
                "SEARCH_TRUNCATED" if truncated else "PERMISSION_FILTERED" if permission_filtered else "ENUMERATION_COMPLETE_WITH_CONSTRUCTIVE_GEOMETRY",
            "global_optimality_proven": False},
        "resource_evaluation": {"supply": profile["internal_supply"],
            "usage": resource_use, "cost_in_objective": False, "unknowns_preserved": True},
        "comparison_scope": {"service_set": pending, "vehicle_ids": sorted(v["vehicle_id"] for v in vehicles),
            "horizon_end": horizon.isoformat(), "profile_version": profile["version"],
            "resource_hash": digest(operations), "cost_profile_hash": digest(profile),
            "forecast_information_hash": digest(req.get("forecasts", []))}}
