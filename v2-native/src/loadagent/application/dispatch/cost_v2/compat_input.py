"""COST-01 input projection for the isolated V2 advisor.

Source: G0 frozen cost_arrangements input normalization. No search is shared.
"""
from copy import deepcopy
from datetime import timedelta
import math
from src.loadagent.domain.inventory import InventoryError, outbound_manifest, require
from src.loadagent.domain.cost_decision import at
from src.loadagent.application.realtime.calendar_resources import normalize_resource_profile, normalize_resource_windows


def vehicle_volume_cm3(vehicle):
    geometry=math.prod(vehicle[key] for key in ('inner_length_cm','inner_width_cm','inner_height_cm'))
    evidence=vehicle.get('capacity_evidence')
    if not evidence or 'effective_volume_m3' not in evidence:
        return geometry
    limit=evidence['effective_volume_m3']
    require(type(limit) in (int,float) and math.isfinite(limit) and limit>0,'VEHICLE_VOLUME_INVALID')
    return min(geometry,limit*1_000_000)


def prepare(snapshot, request):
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
    for key, cap in (("orders", 12), ("vehicles", 6), ("candidates", 512), ("states", 30000), ("seconds", 60)):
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
            {"item": "vehicle_obligation_scope", "reason": "EXISTING_OR_UNUSED_VEHICLE_LIABILITY_NEEDS_EXPLICIT_TERMS"}]}, None
    if any(deadlines.get(i) is None for i in pending):
        return {**common, "status": "SERVICE_DEADLINE_UNKNOWN", "affected_orders": [i for i in pending if deadlines.get(i) is None]}, None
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
        return {**common, "status": "READINESS_UNKNOWN", "affected_orders": missing}, None
    common["ready_order_ids"] = sorted(i for i in order_data if order_data[i]["actual"])
    require(len({c["cargo_id"] for o in order_data.values() for c in o["cargo"]}) ==
            sum(len(o["cargo"]) for o in order_data.values()), "DUPLICATE_HU_ID")
    unavailable = {vid for s in snapshot["shipments"].values() if s["status"] in {"LOCKED", "DEPARTED"}
                   for vid in s["vehicle_ids"]}
    vehicles = [v for v in req["vehicles"] if v["vehicle_id"] not in unavailable]
    if not vehicles:
        return {**common, "status": "NO_FEASIBLE_ARRANGEMENT", "affected_orders": pending,
                "resource_gaps": [{"resource": "VEHICLE", "reason": "NO_AVAILABLE_VEHICLE"}]}, None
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
    fleet_volume = sum(vehicle_volume_cm3(v) for v in vehicles)
    if not req.get('rolling_staging') and (total_weight > fleet_weight + 1e-6 or total_volume > fleet_volume + 1e-6):
        return {**common, "status": "NO_FEASIBLE_ARRANGEMENT", "affected_orders": pending,
                "resource_gaps": [{"resource": "FLEET_CAPACITY", "reason": "NECESSARY_CAPACITY_FAILED",
                    "required_kg": total_weight, "available_kg": fleet_weight,
                    "required_cm3": total_volume, "available_cm3": fleet_volume}]}, None
    operations = deepcopy(req["operations"])
    require(type(operations["load_seconds_per_hu"]) is int and operations["load_seconds_per_hu"] > 0
            and type(operations["departure_seconds"]) is int and operations["departure_seconds"] >= 0,
            "OPERATION_TIMING_REQUIRED")
    impossible = [i for i, data in order_data.items() if max(now, data["ready"]) + timedelta(
        seconds=len(data["cargo"]) * operations["load_seconds_per_hu"] + operations["departure_seconds"])
        > min(horizon, data["deadline"])]
    if impossible and not req.get('rolling_staging'):
        return {**common, "status": "NO_FEASIBLE_ARRANGEMENT", "affected_orders": impossible,
                "rejections": [{"order_ids": [i], "vehicle_id": "ALL",
                                "reason": "SERVICE_OR_WINDOW_CUTOFF"} for i in impossible]}, None
    settings = {"resource_windows": normalize_resource_windows(operations["resource_windows"])}
    if operations.get("resource_profile") is None:
        return {**common, "status": "RESOURCE_UNKNOWN", "affected_orders": pending,
                "resource_gaps": [{"resource": "LABOR_EQUIPMENT_POOLS", "reason": "RESOURCE_PROFILE_REQUIRED"}]}, None
    settings["resource_profile"] = normalize_resource_profile(operations["resource_profile"])
    # Existing protected reservations are projected conservatively; unknown
    # releases remain occupied instead of guessing a future release time.
    reserved_until = now
    unknown_releases = []
    for s in snapshot["shipments"].values():
        if s["status"] in {"LOCKED", "DEPARTED"}:
            # Only a committed simulation schedule can release the global
            # single-dock guard. Its exclusive dock leases remain in the ledger.
            if (s["status"]=="LOCKED" and operations.get("working_docks") and
                    s.get("projected_trip",{}).get("equipment_projection",{}).get("dock") in operations["working_docks"] and
                    any(e["kind"]=="EXECUTION" and e["payload"]["shipment_id"]==s["shipment_id"]
                        for e in snapshot.get("cost_loop",{}).get("events",{}).values())):
                continue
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
                                   "shipment_ids": unknown_releases}]}, None

    return common, (req, now, horizon, profile, limits, pending, order_data, vehicles, lane,
                    operations, settings, reserved_until)
