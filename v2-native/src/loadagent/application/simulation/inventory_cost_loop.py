"""Thin logical-clock/execution bridge around InventoryApplication's COST use cases."""

from copy import deepcopy
from threading import Lock

from src.loadagent.application.dispatch.inventory_cost_runtime import advise
from src.loadagent.application.simulation.precompute_driver import LogicalClock
from src.loadagent.domain.cost_decision import at
from src.loadagent.domain.inventory import InventoryError, digest, require, timestamp

_ADVANCE_LOCK = Lock()


def start(service, *, loop_id, request, events, observed_at, evidence_ref, mode, event_id, expected_revision):
    return service.store.execute(event_id=event_id, kind="COST_LOOP_START", occurred_at=observed_at,
        expected_revision=expected_revision, payload={"loop_id":loop_id,"request":request,"events":events,
            "observed_at":observed_at,"evidence_ref":evidence_ref,"mode":mode})


def schedule_execution(service, *, shipment_id, events, evidence_ref, event_id, expected_revision):
    state = service.store.raw_snapshot()
    require("cost_loop" in state, "LOOP_NOT_STARTED")
    return service.store.execute(event_id=event_id, kind="COST_LOOP_EXECUTION",
        occurred_at=state["cost_loop"]["at"], expected_revision=expected_revision,
        payload={"shipment_id":shipment_id,"events":events,"evidence_ref":evidence_ref})


def _active_wait(state):
    rows = [(did,d) for did,d in state.get("cost_decisions",{}).items()
            if d.get("accepted_wait") and not d["accepted_wait"].get("reviewed_by")]
    return max(rows, key=lambda row:row[1]["snapshot_revision"]) if rows else (None,None)


def _command(service, kind, payload, key, stamp):
    return service.store.execute(event_id=key, kind=kind, payload=payload, occurred_at=stamp,
                                 expected_revision=service.store.raw_snapshot()["revision"])


def _finish(service, operation_id, status, **extra):
    state = service.store.raw_snapshot()
    result = {"status":status,"at":state["cost_loop"]["at"],**extra}
    _command(service,"COST_LOOP_DONE",{"id":operation_id,"result":result},
             "LOOP-DONE-"+digest(operation_id)[:24],state["cost_loop"]["at"])
    return {**result,"revision":service.store.raw_snapshot()["revision"],"duplicate":False}


def advance(service, **request):
    with service.store.cost_loop_guard():
        return _advance(service, **request)


def _advance(service, *, until, event_id, expected_revision, max_boundaries=256):
    require(_ADVANCE_LOCK.acquire(blocking=False), "LOOP_BUSY")
    try:
        state = service.store.raw_snapshot()
        require("cost_loop" in state, "LOOP_NOT_STARTED")
        loop = state["cost_loop"]
        operation = {"id":event_id,"until":at(until).isoformat(),"max_boundaries":max_boundaries}
        refresh_required = False
        old = loop["advances"].get(event_id)
        if old:
            require(all(old[k] == v for k,v in operation.items()),"EVENT_ID_REUSED")
            if old["result"]:
                return {**old["result"],"revision":state["revision"],"duplicate":True}
        else:
            # Reuse the existing snapshot before writing scheduling metadata.
            require(state["revision"] == expected_revision,"REVISION_CONFLICT")
            current = state.get("cost_decisions",{}).get(loop.get("decision_id"))
            refresh_required = bool(current and not current.get("accepted_wait") and
                not current.get("accepted_shipment_id") and state["revision"] != current["snapshot_revision"]+1)
            if current and current["status"] == "ADVICE_READY" and not current.get("accepted_wait") and not current.get("accepted_shipment_id"):
                if state["revision"] == current["snapshot_revision"] + 1:
                    return {"status":"AWAITING_ACCEPTANCE","decision_id":loop["decision_id"],
                            "at":loop["at"],"revision":state["revision"],"duplicate":False}
            service.store.execute(event_id="LOOP-RUN-"+digest(event_id)[:24],kind="COST_LOOP_ADVANCE",
                payload=operation,occurred_at=loop["at"],expected_revision=expected_revision)
        clock = LogicalClock(service.store.raw_snapshot()["cost_loop"]["at"])
        for boundary in range(max_boundaries):
            state = service.store.raw_snapshot(); loop = state["cost_loop"]
            pending_events = [e for e in loop["events"].values() if e["status"] == "PENDING"]
            due = sorted((e for e in pending_events if at(e["at"]) == clock.at),
                         key=lambda e:(0 if e["kind"]=="INVENTORY" else 1,e["sequence"],e["id"]))
            intake=loop.get("intake")
            source=getattr(service,"event_intake",None)
            delivered_page=False
            if intake:
                require(source is not None and source.manifest==intake["manifest"],"EVENT_INTAKE_SOURCE_MISMATCH")
                cursor=intake["cursor"]
                stamp=timestamp(clock.at.isoformat())
                while source.next_time(cursor)==stamp:
                    page=source.due(stamp,cursor)
                    result=_command(service,"COST_LOOP_INTAKE",{"cursor":cursor,"events":page},
                        "LOOP-INTAKE-"+digest([loop["id"],cursor])[:24],stamp)
                    cursor=result["result"]["cursor"]
                    delivered_page=True
            for row in due:
                _command(service,"COST_LOOP_DELIVER",{"id":row["id"]},
                         "LOOP-INPUT-"+digest([loop["id"],row["id"]])[:24],clock.at.isoformat())
            state = service.store.raw_snapshot(); loop = state["cost_loop"]
            staging=getattr(service,"rolling_staging",None)
            staged=False
            if staging:
                commands=staging(clock.at,state)
                for index in range(0,len(commands),512):
                    chunk=commands[index:index+512]
                    _command(service,"COST_LOOP_STAGING",{"commands":chunk},
                             "LOOP-STAGE-"+digest([loop["id"],clock.at.isoformat(),index])[:24],clock.at.isoformat())
                if commands:
                    state=service.store.raw_snapshot()
                    loop=state["cost_loop"]
                    staged=True
            did, waiting = _active_wait(state)
            timer_due = bool(waiting and at(waiting["accepted_wait"]["review_at"]) <= clock.at)
            scope = set(loop["request"]["order_ids"]) | (set(state["orders"])-set(loop["baseline_order_ids"]))
            pending_orders = [oid for oid,o in state["orders"].items() if oid in scope
                              and o["status"] in {"OPEN","RESERVED"} and (loop["request"].get("multi_lane_rolling") or o["lane"] ==
                              state["orders"][loop["request"]["order_ids"][0]]["lane"])]
            review=staging.should_review(clock.at,state,timer_due) if staging else True
            trigger=review if staging else (due or delivered_page or timer_due or
                    loop["decision_id"] is None or boundary == 0 and refresh_required)
            if trigger and pending_orders and clock.at < at(loop["horizon_end"]):
                req = deepcopy(loop["request"])
                req.update(observed_at=clock.at.isoformat(),loop_id=loop["id"],loop_advance_id=event_id)
                req["order_ids"] = sorted(set(req["order_ids"]).intersection(state["orders"]) | set(pending_orders))
                if staging:
                    req=staging.scoped_request(req,state)
                for oid in pending_orders if not staging else req["order_ids"]:
                    req["deadlines"].setdefault(oid,state["orders"][oid].get("service_deadline"))
                key = "LOOP-REVIEW-"+digest([loop["id"],clock.at.isoformat(),state["revision"]])[:24]
                result = advise(service,request=req,event_id=key,expected_revision=state["revision"],supersedes=did)
                if result["advice"]["status"] == "ADVICE_READY":
                    return {"status":"AWAITING_ACCEPTANCE","decision_id":result["decision_id"],
                            "at":clock.at.isoformat(),"revision":result["revision"],"duplicate":False}
            state = service.store.raw_snapshot(); loop = state["cost_loop"]
            pending_events = [e for e in loop["events"].values() if e["status"] == "PENDING"]
            did, waiting = _active_wait(state)
            unfinished = [s for s in state["shipments"].values() if s.get("cost_record") and
                (s["status"] == "LOCKED" or any(not t["events"].get("VEHICLE_RELEASED")
                    for t in s["cost_record"]["actual"]["trips"]))]
            next_input=source.next_time(loop["intake"]["cursor"]) if intake else None
            if intake and next_input is None:
                require(loop["intake"]["delivered"]==loop["intake"]["manifest"]["count"],"EVENT_INTAKE_INCOMPLETE")
            if not next_input and not pending_events and not pending_orders and not unfinished:
                return _finish(service,event_id,"COMPLETE")
            if clock.at >= at(until):
                return _finish(service,event_id,"AT_HORIZON",pending_order_ids=pending_orders)
            times = [at(until)] + [at(e["at"]) for e in pending_events if at(e["at"]) > clock.at]
            if staging:
                warehouse_time=staging.next_time(clock.at.timestamp())
                if warehouse_time is not None:
                    from datetime import datetime, timezone
                    times.append(datetime.fromtimestamp(warehouse_time,tz=timezone.utc))
            if next_input is not None:
                require(clock.at<at(next_input)<=at(loop["horizon_end"]),"EVENT_INTAKE_CLOCK_INVALID")
                times.append(at(next_input))
            if waiting and at(waiting["accepted_wait"]["review_at"]) > clock.at:
                times.append(at(waiting["accepted_wait"]["review_at"]))
            clock.at = min(times)
            _command(service,"COST_LOOP_CLOCK",{"at":clock.at.isoformat()},
                     "LOOP-CLOCK-"+digest([loop["id"],clock.at.isoformat()])[:24],clock.at.isoformat())
        return _finish(service,event_id,"BOUNDARY_BUDGET_REACHED")
    finally:
        _ADVANCE_LOCK.release()
