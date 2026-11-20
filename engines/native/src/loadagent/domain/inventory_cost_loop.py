"""Scheduling metadata in the existing inventory journal; no parallel stock ledger."""

from copy import deepcopy

from src.loadagent.domain.cost_decision import at
from src.loadagent.domain.inventory import apply, digest, identifier, require, timestamp


def _queued(event, now, horizon):
    row = deepcopy(event)
    identifier(row["id"])
    row["at"] = timestamp(row["at"])
    require(now <= at(row["at"]) <= horizon, "EVENT_OUTSIDE_LOOP_WINDOW")
    require(type(row["sequence"]) is int and row["sequence"] >= 0, "EVENT_SEQUENCE_REQUIRED")
    require(row["kind"] in {"INVENTORY", "EXECUTION"}, "LOOP_EVENT_KIND_INVALID")
    require(isinstance(row["payload"], dict), "LOOP_EVENT_PAYLOAD_REQUIRED")
    if row["kind"] == "INVENTORY":
        allowed = {"RECEIVE", "SPLIT_HU", "QUALITY", "CREATE_ORDER", "RESERVE", "PICK_CONFIRMED",
                   "VERIFY_DIFFERENCE", "CANCEL_ORDER", "RETURN_VERIFIED", "PACK_CONFIRMED",
                   "HU_ARRIVED_OUTBOUND", "VEHICLE_ARRIVED"}
        require(row["payload"].get("kind") in allowed, "LOOP_COMMAND_NOT_ALLOWED")
        p = row["payload"]["payload"]
        for key in ("received_at", "arrived_at"):
            if key in p:
                require(at(p[key]) <= at(row["at"]), "FUTURE_FACT_NOT_ALLOWED")
    row["status"] = "PENDING"
    return row


def record_decision(state, did, advice):
    """Attach scheduling result inside COST_ADVICE's original transaction/version."""
    req = advice.get("request", {})
    if not req.get("loop_id"):
        return
    loop = state["cost_loop"]
    require(req["loop_id"] == loop["id"], "LOOP_ID_MISMATCH")
    loop["decision_id"] = did
    operation = loop["advances"].get(req.get("loop_advance_id"))
    if advice["status"] == "ADVICE_READY" and operation and operation["result"] is None:
        operation["result"] = {
            "status": "AWAITING_ACCEPTANCE", "decision_id": did, "at": loop["at"]}


def change(state, kind, p):
    revision = state["revision"]
    if kind == "COST_LOOP_START":
        require(p["mode"] == "SIMULATION", "SIMULATION_ONLY")
        require("cost_loop" not in state, "LOOP_ALREADY_STARTED")
        identifier(p["loop_id"])
        require(bool(p["evidence_ref"]), "SCENARIO_EVIDENCE_REQUIRED")
        now, horizon = at(p["observed_at"]), at(p["request"]["horizon_end"])
        require(now < horizon and at(p["request"]["observed_at"]) == now, "LOOP_WINDOW_INVALID")
        require(isinstance(p["events"], list) and len(p["events"]) <= 512, "LOOP_EVENT_LIMIT")
        rows = [_queued(e, now, horizon) for e in p["events"]]
        require(len({e["id"] for e in rows}) == len(rows), "DUPLICATE_LOOP_EVENT")
        state["cost_loop"] = {"schema": "loadagent-continuous-cost-loop-v1", "id": p["loop_id"],
            "mode": "SIMULATION", "at": now.isoformat(), "horizon_end": horizon.isoformat(),
            "evidence_ref": p["evidence_ref"], "request": deepcopy(p["request"]),
            "baseline_order_ids": sorted(state["orders"]),
            "events": {e["id"]: e for e in rows}, "advances": {}, "decision_id": None}
        result = {"status": "READY", "at": now.isoformat()}
    else:
        loop = state["cost_loop"]
        require(loop["mode"] == "SIMULATION", "SIMULATION_ONLY")
        if kind == "COST_LOOP_ADVANCE":
            identifier(p["id"])
            require(at(loop["at"]) <= at(p["until"]) <= at(loop["horizon_end"]), "CLOCK_REWIND_OR_WINDOW")
            require(type(p["max_boundaries"]) is int and 1 <= p["max_boundaries"] <= 1024, "BOUNDARY_BUDGET_INVALID")
            require(p["id"] not in loop["advances"], "ADVANCE_ALREADY_EXISTS")
            loop["advances"][p["id"]] = {**deepcopy(p), "result": None}
            result = {"status": "RUNNING"}
        elif kind == "COST_LOOP_CLOCK":
            require(at(loop["at"]) <= at(p["at"]) <= at(loop["horizon_end"]), "CLOCK_REWIND_OR_WINDOW")
            loop["at"] = timestamp(p["at"])
            result = {"status": "CLOCK_ADVANCED", "at": loop["at"]}
        elif kind == "COST_LOOP_DELIVER":
            row = loop["events"][p["id"]]
            require(row["status"] == "PENDING" and at(row["at"]) == at(loop["at"]), "LOOP_EVENT_NOT_DUE")
            if row["kind"] == "INVENTORY":
                command = row["payload"]
                state, inner = apply(state, command["kind"], command["payload"])
            else:
                state, inner = apply(state, "COST_FEEDBACK", row["payload"])
            state["cost_loop"]["events"][p["id"]].update(status="DELIVERED", result=inner)
            result = {"status": "DELIVERED", "event_id": p["id"], "business_result": inner}
        elif kind == "COST_LOOP_EXECUTION":
            shipment = state["shipments"].get(p["shipment_id"])
            require(shipment and shipment["status"] in {"LOCKED", "DEPARTED"} and shipment.get("cost_record"),
                    "COST_SHIPMENT_REQUIRED")
            require(p["evidence_ref"] and p["events"] and len(p["events"]) <= 256, "EXECUTION_SCHEDULE_REQUIRED")
            original = shipment["cost_record"]
            facts = {e["id"]:e for e in original["actual_events"]}
            for queued in loop["events"].values():
                if queued["kind"] == "EXECUTION" and queued["payload"]["shipment_id"] == p["shipment_id"]:
                    for e in queued["payload"]["events"]:
                        facts[e["id"]] = e
            grouped = {}
            for event in p["events"]:
                require(event.get("source_ref", "").startswith(("SIMULATION", "CONTROLLED")), "SIMULATION_FEEDBACK_SOURCE_REQUIRED")
                require(at(event["at"]) <= at(event["visible_at"]), "EVENT_VISIBILITY_INVALID")
                require(event["kind"] in {"HANDLING_STARTED","CARGO_PLACED","LOADING_COMPLETED",
                    "VEHICLE_DEPARTED","VEHICLE_RELEASED","TASK_CANCELLED","EXTERNAL_RESCUE_CONFIRMED",
                    "BILLING_STARTED","BILLING_ENDED"},"EXECUTION_EVENT_KIND_INVALID")
                trip = shipment["projected_trip"]
                require(event["trip_id"] == trip["trip_id"] and event["vehicle_id"] == trip["vehicle_id"],
                        "EXECUTION_MANIFEST_MISMATCH")
                require(event["id"] not in facts or digest(facts[event["id"]]) == digest(event),"EVENT_ID_REUSED")
                facts[event["id"]] = event
                grouped.setdefault(timestamp(event["visible_at"]), []).append(deepcopy(event))
            from src.loadagent.domain.task_responsibility import evaluate_task_responsibility
            # Validate a conditional feedback schedule, but store no future facts
            # in the inventory or actual responsibility ledger.
            evaluate_task_responsibility(events=list(facts.values()),terms=original["terms"],
                observed_at=max((e["visible_at"] for e in facts.values()),key=at),coverage="COMPLETE",
                context=original["context"])
            rows = []
            for stamp, events in sorted(grouped.items()):
                key = "EXEC-" + digest([p["shipment_id"], stamp, events])[:24]
                body = {"shipment_id": p["shipment_id"], "events": events, "observed_at": stamp,
                        "execution_ref": p["evidence_ref"]}
                row = _queued({"id": key, "at": stamp, "sequence": 0, "kind": "EXECUTION", "payload": body},
                              at(loop["at"]), at(loop["horizon_end"]))
                old = loop["events"].get(key)
                require(old is None or {k:v for k,v in old.items() if k not in {"status","result"}} ==
                        {k:v for k,v in row.items() if k != "status"}, "EVENT_ID_REUSED")
                if old is None:
                    loop["events"][key] = row
                rows.append(key)
            result = {"status": "SCHEDULED", "event_ids": rows}
        elif kind == "COST_LOOP_DONE":
            loop["advances"][p["id"]]["result"] = deepcopy(p["result"])
            result = deepcopy(p["result"])
        else:
            require(False, "LOOP_COMMAND_INVALID")
    state["revision"] = revision
    return state, result
