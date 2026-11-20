"""COST-01 projections use the same obligation evaluator as actual feedback."""

from copy import deepcopy
from datetime import datetime, timedelta

from src.loadagent.domain.inventory import require, timestamp
from src.loadagent.domain.task_responsibility import evaluate_task_responsibility


def at(value):
    return datetime.fromisoformat(timestamp(value))


def liability_for_trip(trip, profile, *, scenario_id, deadline_map, observed_at, horizon_end):
    """Price an explicit conditional schedule. Events here are predictions only."""
    tid, vid = trip["trip_id"], trip["vehicle_id"]
    events = []

    def event(kind, when, **extra):
        events.append({"id": f"{tid}/{kind}/{len(events)}", "kind": kind, "at": when,
                       "visible_at": when, "source_ref": "PREDICTION:" + profile["basis_ref"],
                       "trip_id": tid, "vehicle_id": vid, **extra})

    declared_at = min(at(observed_at), at(trip["arrival_at"]), at(trip["charge_start_at"])).isoformat()
    event("TASK_DECLARED", declared_at, orders=trip["orders"])
    event("VEHICLE_ARRIVED", trip["arrival_at"])
    billing_active = at(trip["charge_start_at"]) <= at(trip["start_at"])
    if billing_active:
        event("BILLING_STARTED", trip["charge_start_at"])
    for oid, ready in trip["ready_at"].items():
        event("CARGO_ARRIVED", trip["cargo_arrival_at"][oid], order_id=oid)
        event("CARGO_READY", ready, order_id=oid)
    event("VEHICLE_COMMITTED", trip["commit_at"], orders=trip["orders"])
    event("HANDLING_STARTED", trip["start_at"])
    if billing_active:
        event("BILLING_ENDED", trip["start_at"])
    for oid, ids in trip["orders"].items():
        for cid in ids:
            event("CARGO_PLACED", trip["end_at"], order_id=oid, cargo_id=cid)
    event("LOADING_COMPLETED", trip["end_at"])
    event("VEHICLE_DEPARTED", trip["departure_at"])
    event("VEHICLE_RELEASED", trip["departure_at"])
    common = {"trip_id": tid, "basis_ref": profile["basis_ref"] + ":" + profile["version"],
              "payer": "CENTER", "payee": trip["payee"]}
    quote_id = tid + "/quote"
    terms = [{**common, "id": quote_id, "kind": "FIXED", "component_id": "trip_quote",
              "trigger_kind": "VEHICLE_COMMITTED", "amount_cents": trip["quote_cents"],
              "cancel_before_start_cents": profile["cancel_before_start_cents"]},
             {**common, "id": tid + "/wait", "kind": "TIME", "component_id": "vehicle_wait",
              "start_kind": "BILLING_STARTED", "end_kind": "BILLING_ENDED",
              "activation_kind": "VEHICLE_COMMITTED",
              "rate_cents_per_hour": profile["wait_rate_cents_per_hour"],
              "free_seconds": profile["free_wait_seconds"]}]
    terms.append({**common, "id": tid + "/rescue", "kind": "FIXED", "component_id": "external_rescue",
                  "trigger_kind": "EXTERNAL_RESCUE_CONFIRMED", "amount_cents": profile["external_rescue_cents"]})
    if 'manual_cost_cents' in trip:
        terms.append({**common,'payee':'SIM-ASSISTANT','id':tid+'/manual','kind':'FIXED','component_id':'manual_assistance',
            'trigger_kind':'VEHICLE_DEPARTED','amount_cents':trip['manual_cost_cents'],'cancel_before_start_cents':0})
    for component in profile["quote_includes"]:
        terms.append({**common, "id": tid + "/" + component, "kind": "TIME",
                      "component_id": component, "start_kind": "VEHICLE_COMMITTED",
                      "end_kind": "VEHICLE_DEPARTED", "rate_cents_per_hour": None,
                      "free_seconds": 0, "included_in": quote_id})
    context = {"scenario_id": scenario_id, "scope_id": tid,
               "rule_version": profile["version"], "service_deadlines": deadline_map}
    # Declare the billing scope at the frozen start, without hypothetical
    # commitment. Any already accrued time liability is explicitly subtracted.
    baseline_events = [e for e in events if e["kind"] in {"TASK_DECLARED", "VEHICLE_ARRIVED", "BILLING_STARTED"}
                       and at(e["at"]) <= at(observed_at)]
    baseline = evaluate_task_responsibility(events=baseline_events, terms=terms,
        observed_at=observed_at, coverage="COMPLETE", context=context)
    predicted = evaluate_task_responsibility(events=events, terms=terms,
        observed_at=horizon_end, coverage="COMPLETE", context=context, previous=baseline)
    return {"terms": terms, "context": context, "predicted_events": events,
            "baseline": baseline, "predicted": predicted,
            "increment_cents": predicted["increment_cents"]}


def evaluate_actual(record, events, observed_at):
    """Cumulative actual events retain IDs and are independent of predicted events."""
    require(all(not e.get("source_ref", "").startswith("PREDICTION:") and
                at(e["at"]) <= at(observed_at) and at(e["visible_at"]) <= at(observed_at)
                for e in events), "ACTUAL_FEEDBACK_REQUIRED")
    evaluation = evaluate_task_responsibility(events=events, terms=record["terms"],
        observed_at=observed_at, coverage="COMPLETE", context=record["context"],
        previous=record.get("actual"))
    prediction = record["predicted"]["payable_cents"]
    actual = evaluation["payable_cents"]
    late = [row["order_id"] for row in evaluation["service"] if row["status"] == "LATE"]
    missing = [{"item": "contract_late_terms", "order_ids": late}] if late else []
    predicted_by_id = {c["id"]: c for c in record["predicted"]["charges"]}
    differences = []
    for c in evaluation["charges"]:
        p = predicted_by_id[c["id"]]
        differences.append({"id": c["id"], "predicted_cents": p["amount_cents"],
            "actual_cents": c["amount_cents"], "delta_cents": None if c["amount_cents"] is None or
            p["amount_cents"] is None else c["amount_cents"] - p["amount_cents"],
            "predicted_start": p["start_at"], "actual_start": c["start_at"],
            "predicted_end": p["end_at"], "actual_end": c["end_at"],
            "basis_ref": c["basis_ref"]})
    return {"actual": evaluation, "actual_events": deepcopy(events), "variance": differences,
            "actual_total_cents": None if missing else actual, "missing_actual_costs": missing,
            "cost_status": "INCOMPLETE_COST" if missing or actual is None else "COMPLETE",
            "variance_cents": None if prediction is None or actual is None or missing else actual - prediction}
