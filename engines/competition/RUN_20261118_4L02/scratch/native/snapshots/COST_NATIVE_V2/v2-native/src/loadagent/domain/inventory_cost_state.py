"""Atomic COST-01 commands reuse inventory draft, lock and departure guards."""

from copy import deepcopy

from src.loadagent.domain.cost_decision import at, evaluate_actual
from src.loadagent.domain.inventory import apply_intake_command, digest, outbound_manifest, require
from src.loadagent.domain.business_contract import verify_pooling_evidence


def change(state, kind, p, *, event_schema_version=2):
    revision = state["revision"]
    decisions = state.setdefault("cost_decisions", {})
    if kind == "COST_ADVICE":
        did = p["decision_id"]
        require(did not in decisions, "DECISION_ALREADY_EXISTS")
        require(p["advice"]["snapshot_revision"] == revision, "STALE_COST_SNAPSHOT")
        decisions[did] = deepcopy(p["advice"])
        from src.loadagent.domain.inventory_cost_loop import record_decision
        record_decision(state, did, p["advice"])
        if p.get("supersedes"):
            decisions[p["supersedes"]]["accepted_wait"]["reviewed_by"] = did
        result = {"decision_id": did, "status": p["advice"]["status"]}
    elif kind == "COST_WAKE":
        advice = decisions[p["decision_id"]]
        advice["accepted_wait"]["review_at"] = p["review_at"]
        advice["accepted_wait"]["trigger"] = p["trigger"]
        result = {"status": "REVIEW_SCHEDULED", "review_at": p["review_at"]}
    elif kind == "COST_ACCEPT":
        advice = decisions[p["decision_id"]]
        accepted_permissions = []
        if event_schema_version == 2 and advice.get("status") == "ADVICE_READY":
            selected = advice.get("recommendation") or {}
            require(selected.get("trips"), "POOL_PERMISSION_EVIDENCE_MISSING")
            members = [oid for trip in selected["trips"] for oid in trip["order_ids"]]
            require(len(members) == len(set(members)) and sorted(members) == sorted(advice["service_set"]),
                    "POOL_MEMBERS_CHANGED_REPLAN_REQUIRED")
            for trip in selected["trips"]:
                saved = trip.get("permission_evaluation")
                proof = verify_pooling_evidence(state, trip["order_ids"], saved,
                    evaluated_at=p["at"], scenario_id=advice["scenario_id"])
                require(proof["valid"], proof.get("reason", "POOL_PERMISSION_NOT_ALLOW"))
                planned = verify_pooling_evidence(state, trip["order_ids"], saved,
                    evaluated_at=trip["start_at"], scenario_id=advice["scenario_id"])
                require(planned["valid"], planned.get("reason", "POOL_PERMISSION_NOT_ALLOW"))
                accepted_permissions.append({"schema": "accepted-pooling-evidence-v1", "scenario_id": advice["scenario_id"],
                    "permission_version": saved["permission_version"], "policy_ref": deepcopy(saved["policy_ref"]),
                    "candidate_evaluation": deepcopy(saved), "accepted_evaluation": proof["evaluation"]})
        require(advice["snapshot_revision"] + 1 == revision, "STALE_COST_SNAPSHOT")
        require(advice["status"] == "ADVICE_READY" and advice["economic_winner"] and
                advice["economic_winner"] == p["candidate_id"] and p.get("actor"), "ECONOMIC_WINNER_REQUIRED")
        selected = advice["recommendation"]
        require(at(p["at"]) >= at(advice["observed_at"]), "ACTION_TIME_INVALID")
        if selected["action"] == "WAIT":
            require(at(p["at"]) <= at(selected["wait"]["review_at"]), "REVIEW_REQUIRED")
        for other_id, other in decisions.items():
            if other_id != p["decision_id"] and other.get("accepted_wait") and not other["accepted_wait"].get("reviewed_by"):
                if set(other["service_set"]).intersection(advice["service_set"]):
                    other["accepted_wait"]["reviewed_by"] = p["decision_id"]
        if selected["action"] == "WAIT":
            advice["accepted_wait"] = {**deepcopy(selected["wait"]), "actor": p["actor"]}
            if event_schema_version == 2:
                advice["accepted_pooling_evidence"] = accepted_permissions
            result = {"status": "WAITING", **selected["wait"], "orders_locked": []}
        else:
            trip = selected["trips"][0]
            require(trip["all_actual"] and at(p["at"]) <= at(trip["start_at"]), "REVIEW_REQUIRED")
            manifest = outbound_manifest(state, trip["order_ids"])
            require(sorted(c["cargo_id"] for c in manifest["cargo"]) == sorted(trip["hu_ids"]), "STALE_MANIFEST")
            sid = p["shipment_id"]
            record = deepcopy(trip["cost_record"])
            prefix = [e for e in record["predicted_events"] if e["kind"] in {
                "TASK_DECLARED", "VEHICLE_ARRIVED", "BILLING_STARTED", "CARGO_ARRIVED", "CARGO_READY", "VEHICLE_COMMITTED"}
                and at(e["at"]) <= at(p["at"])]
            for e in prefix:
                e["source_ref"] = "INVENTORY_ACCEPT:" + p["actor"]
            record.update(evaluate_actual(record, prefix, p["at"]))
            payload = {"shipment_id": sid, "order_ids": trip["order_ids"],
                "manifest_fingerprint": manifest["fingerprint"], "manifest": manifest,
                "hu_ids": trip["hu_ids"], "vehicle_ids": [trip["vehicle_id"]],
                "placements": trip["placements"], "checks": trip["checks"], "vehicles": [trip["vehicle"]],
                "cost_decision_id": p["decision_id"], "cost_record": record, "projected_trip": trip}
            if event_schema_version == 2:
                payload["accepted_pooling_evidence"] = accepted_permissions[0]
            # Observation-only record; never used by acceptance or state transitions.
            admission = trip.get("rule_admission")
            if admission is not None:
                payload["rule_admission"] = deepcopy(admission)
                payload["rule_admission_source"] = "projected_trip"
            from src.loadagent.domain.inventory_cost_resources import reserve
            payload["resource_allocations"] = reserve(state, trip)
            state, _ = apply_intake_command(state, "REGISTER_DRAFT", payload)
            state, result = apply_intake_command(state, "CONFIRM_SHIPMENT", {"shipment_id": sid, "actor": p["actor"]})
            state["cost_decisions"][p["decision_id"]]["accepted_shipment_id"] = sid
            result.update(shipment_id=sid, predicted_increment_cents=trip["cost_record"]["increment_cents"])
    else:
        shipment = state["shipments"][p["shipment_id"]]
        require(shipment["status"] in {"LOCKED", "DEPARTED"} and shipment.get("cost_record"), "COST_SHIPMENT_REQUIRED")
        record = shipment["cost_record"]
        merged = {e["id"]: deepcopy(e) for e in record["actual_events"]}
        for event in p["events"]:
            require(event["id"] not in merged or digest(merged[event["id"]]) == digest(event), "EVENT_ID_REUSED")
            merged[event["id"]] = deepcopy(event)
        for event in list(merged.values()):
            if event["kind"] == "HANDLING_STARTED" and any(e["kind"] == "BILLING_STARTED"
                    and at(e["at"]) <= at(event["at"]) for e in merged.values()):
                ended = {**event, "id": event["id"] + "/billing-end", "kind": "BILLING_ENDED"}
                merged[ended["id"]] = ended
        updated = evaluate_actual(record, list(merged.values()), p["observed_at"])
        actual = updated["actual"]
        for task in actual["trips"]:
            require(task["vehicle_id"] in shipment["vehicle_ids"] and
                    sorted(cid for ids in task["orders"].values() for cid in ids) == sorted(shipment["hu_ids"]),
                    "EXECUTION_MANIFEST_MISMATCH")
        require(len(actual["trips"]) == 1, "EXECUTION_MANIFEST_MISMATCH")
        shipment["cost_record"].update(updated)
        task = actual["trips"][0]
        from src.loadagent.domain.inventory_cost_resources import apply_feedback
        apply_feedback(state, shipment, task)
        times = task["events"]
        start = times.get("HANDLING_STARTED")
        end = times.get("VEHICLE_DEPARTED") or p["observed_at"]
        windows = shipment["projected_trip"]["resource_settings"]["resource_windows"].get(
            shipment["projected_trip"]["lane"], [])
        if start and not any(at(w["start"]) <= at(start) and at(end) <= at(w["end"]) for w in windows):
            record = shipment["cost_record"]
            record["missing_actual_costs"].append({"item": "resource_calendar_exception_terms"})
            record.update(actual_total_cents=None, cost_status="INCOMPLETE_COST", variance_cents=None)
        if "HANDLING_STARTED" in times:
            shipment["execution_status"] = ("DEPARTED" if "VEHICLE_DEPARTED" in times else
                "LOADED" if "LOADING_COMPLETED" in times else "LOADING")
            for hid in task["placed_cargo_ids"]:
                state["hus"][hid]["execution_status"] = "LOADED"
        if "VEHICLE_DEPARTED" in times and shipment["status"] != "DEPARTED":
            state, _ = apply_intake_command(state, "DEPARTURE_CONFIRMED", {"shipment_id": p["shipment_id"],
                "loaded_hu_ids": task["placed_cargo_ids"], "departed_vehicle_ids": shipment["vehicle_ids"],
                "execution_ref": p["execution_ref"], "departed_at": times["VEHICLE_DEPARTED"]})
        elif task["cancelled"] and "VEHICLE_RELEASED" in times:
            require(not task["placed_cargo_ids"], "PARTIAL_LOAD_RECOVERY_REQUIRED")
            state["shipments"][p["shipment_id"]]["status"] = "RELEASED"
            for oid in shipment["order_ids"]:
                state["orders"][oid]["status"] = "RESERVED"
        result = {"status": state["shipments"][p["shipment_id"]]["status"],
                  "actual_payable_cents": state["shipments"][p["shipment_id"]]["cost_record"]["actual_total_cents"],
                  "known_payable_cents": actual["known_payable_cents"],
                  "cost_status": state["shipments"][p["shipment_id"]]["cost_record"]["cost_status"],
                  "missing_actual_costs": state["shipments"][p["shipment_id"]]["cost_record"]["missing_actual_costs"],
                  "variance_cents": state["shipments"][p["shipment_id"]]["cost_record"]["variance_cents"], "variance": updated["variance"]}
    # Composite business command has exactly one journal revision and transaction.
    state["revision"] = revision
    return state, result
