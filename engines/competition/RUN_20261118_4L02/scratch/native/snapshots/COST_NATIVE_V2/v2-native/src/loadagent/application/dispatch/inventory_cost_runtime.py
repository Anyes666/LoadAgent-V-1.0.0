"""Use-case bridge: current inventory -> existing advisor -> atomic acceptance."""

from copy import deepcopy
from datetime import timedelta
import inspect

from src.loadagent.application.dispatch.rolling_advisor import RollingDispatchAdvisor
from src.loadagent.domain.inventory import InventoryError, digest, require
from src.loadagent.domain.cost_decision import at


COST_GEOMETRY_MODE = "block_space"
COST_GEOMETRY_SORTING_STRATEGY = "destination_lifo"


def _cost_verify_layout(service, budget):
    """Route COST geometry to BlockSpace and pass the per-call budget.

    Tests or audit harnesses may monkeypatch ``verify_manifest`` with a narrower
    signature; in that case the original callable is used unchanged (legacy path).
    """
    target = service.verify_manifest
    try:
        parameters = inspect.signature(target).parameters
    except (TypeError, ValueError):
        parameters = {}
    supports_budget = "geometry_time_budget_seconds" in parameters
    supports_mode = "geometry_mode" in parameters
    if not supports_budget and not supports_mode:
        return target

    def verify(manifest, vehicles, geometry_time_budget_seconds=None):
        kwargs = {}
        if supports_budget:
            kwargs["geometry_time_budget_seconds"] = (
                budget if geometry_time_budget_seconds is None else geometry_time_budget_seconds)
        if supports_mode:
            kwargs["geometry_mode"] = COST_GEOMETRY_MODE
        return target(manifest, vehicles, **kwargs)

    return verify


def advise(service, *, request, event_id, expected_revision, supersedes=None):
    raw = deepcopy(request)
    initial = service.store.raw_snapshot()
    did = "DEC-" + digest(event_id)[:20]
    old = initial.get("cost_decisions", {}).get(did)
    if old is not None:
        require(old["input_hash"] == digest(raw), "EVENT_ID_REUSED")
        return {"decision_id": did, "advice": old, "duplicate": True}
    state, ready = service.store.cost_snapshot(raw["observed_at"])
    require(state["revision"] == expected_revision, "REVISION_CONFLICT")
    internal = {**raw, "actual_ready_at": ready}
    from src.loadagent.application.inventory import DEFAULT_GEOMETRY_TIME_BUDGET_SECONDS
    geometry_budget = DEFAULT_GEOMETRY_TIME_BUDGET_SECONDS
    advisor = getattr(service, "cost_advisor", None) or RollingDispatchAdvisor.advise_inventory_cost
    advice = advisor(
        snapshot=state, request=internal,
        verify_layout=_cost_verify_layout(service, geometry_budget),
        geometry_time_budget_seconds=geometry_budget)
    geometry_config = {"algorithm": {"mode": COST_GEOMETRY_MODE}, "vehicle_search": True,
                       "time_budget_seconds": geometry_budget,
                       "sorting_strategy": COST_GEOMETRY_SORTING_STRATEGY}
    advice["geometry"] = {"mode": COST_GEOMETRY_MODE,
                          "sorting_strategy": COST_GEOMETRY_SORTING_STRATEGY,
                          "sorting_strategy_source": "block_space_solver_default",
                          "time_budget_seconds": geometry_budget,
                          "config_hash": digest(geometry_config)}
    advice.update(input_hash=digest(raw), request=raw)
    advice["pooling_input"] = {"policy_ref": deepcopy(state.get("active_pooling_policy")),
                               "snapshot_revision": state["revision"], "assumption_status": "ASSUMED"}
    if supersedes and advice["status"] != "ADVICE_READY":
        previous_wait = state["cost_decisions"][supersedes]["accepted_wait"]
        latest = at(previous_wait["latest_start_at"])
        if at(raw["observed_at"]) >= latest or advice["status"] == "NO_FEASIBLE_ARRANGEMENT":
            advice["escalation"] = {"reason": "WAIT_DEADLINE_REACHED" if at(raw["observed_at"]) >= latest
                else "NO_FEASIBLE_ARRANGEMENT", "affected_orders": advice["service_set"],
                "latest_start_at": latest.isoformat(), "required_action": "MANUAL_REPLAN_OR_EXTRA_CAPACITY"}
        else:
            advice["accepted_wait"] = deepcopy(previous_wait)
            advice["accepted_wait"].pop("reviewed_by", None)
            advice["accepted_wait"]["review_at"] = min(latest, at(raw["observed_at"]) + timedelta(
                seconds=raw["profile"]["general_review_seconds"])).isoformat()
    receipt = service.store.execute(event_id=event_id, kind="COST_ADVICE",
        payload={"decision_id": did, "advice": advice, "supersedes": supersedes}, occurred_at=raw["observed_at"],
        expected_revision=expected_revision)
    return {**receipt, "decision_id": did, "advice": advice}


def review(service, *, decision_id, observed_at, event_id, expected_revision):
    state = service.store.snapshot()
    req = deepcopy(state["cost_decisions"][decision_id]["request"])
    req["observed_at"] = observed_at
    lane = state["orders"][req["order_ids"][0]]["lane"]
    for oid, order in state["orders"].items():
        if order["lane"] == lane and order["status"] in {"OPEN", "RESERVED"} and oid not in req["order_ids"]:
            req["order_ids"].append(oid)
            req["deadlines"][oid] = order.get("service_deadline")
    return advise(service, request=req, event_id=event_id, expected_revision=expected_revision,
                  supersedes=decision_id if state["cost_decisions"][decision_id].get("accepted_wait") else None)


def inventory_changed(service, kind, occurred_at, event_id):
    state = service.store.snapshot()
    waits = [(did, d) for did, d in state.get("cost_decisions", {}).items()
             if d.get("accepted_wait") and not d["accepted_wait"].get("reviewed_by")]
    if not waits:
        return None
    did, d = max(waits, key=lambda item: item[1]["snapshot_revision"])
    critical = kind in {"HU_ARRIVED_OUTBOUND", "QUALITY", "COST_FEEDBACK", "VEHICLE_ARRIVED", "SET_RESEARCH_POOLING_POLICY"}
    due = at(d["accepted_wait"]["review_at"])
    if critical or at(occurred_at) >= due:
        try:
            return review(service, decision_id=did, observed_at=occurred_at,
                          event_id=event_id + "/cost-review", expected_revision=state["revision"])
        except InventoryError as exc:
            return {"status": "REVIEW_REQUIRED", "reason": exc.code}
    next_at = min(due, at(occurred_at) + timedelta(seconds=d["request"]["profile"]["general_review_seconds"]))
    return service.store.execute(event_id=event_id + "/cost-wake", kind="COST_WAKE",
        payload={"decision_id": did, "review_at": next_at.isoformat(), "trigger": kind},
        occurred_at=occurred_at, expected_revision=state["revision"])


def accept(service, *, decision_id, candidate_id, shipment_id, actor, at, event_id, expected_revision):
    return service.store.execute(event_id=event_id, kind="COST_ACCEPT", expected_revision=expected_revision,
        occurred_at=at, payload={"decision_id": decision_id, "candidate_id": candidate_id,
                                "shipment_id": shipment_id, "actor": actor, "at": at})


def feedback(service, *, shipment_id, events, observed_at, execution_ref, event_id, expected_revision):
    require(isinstance(execution_ref, str) and bool(execution_ref.strip()), "EXECUTION_REFERENCE_REQUIRED")
    # Idempotency is resolved by SQLite before business transition validation.
    # Store only caller feedback; merging is performed deterministically in domain.
    return service.store.execute(event_id=event_id, kind="COST_FEEDBACK", expected_revision=expected_revision,
        occurred_at=observed_at, payload={"shipment_id": shipment_id, "events": events,
            "observed_at": observed_at, "execution_ref": execution_ref})
