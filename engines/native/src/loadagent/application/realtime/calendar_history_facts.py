"""Freeze only already observed business facts; never invoke a solver for history."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from src.loadagent.infrastructure.persistence.calendar_history import fingerprint
from .calendar_operations import operation_settings
from .calendar_release_timing import POLICY_VERSION, SETTLE_SECONDS


def runtime_parameters(plan: dict, fixture: dict) -> dict:
    parameters = {
        "time_scale": 1,
        "calculation_strategy": "S1",
        "deep_check": "block_space",
        "operations": operation_settings(plan.get("operations")),
        "lane_fixture_fingerprint": fingerprint(fixture),
        "business_policy": plan.get("business_policy"),
        "business_contract": plan.get("business_contract"),
    }
    if plan.get('accounting'):
        parameters['accounting'] = plan['accounting']
    if plan.get("business_policy") and parameters["operations"].get("rolling_matching_enabled"):
        parameters["rolling_release_policy"] = {
            "version": POLICY_VERSION,
            "settle_seconds": SETTLE_SECONDS,
            "max_arrived_types": 4,
            "max_groups_per_type": 2,
        }
    return parameters


def producer_fingerprint() -> str:
    root = Path(__file__).resolve().parents[4]
    paths = [
        "src/loadagent/application/realtime/calendar_runtime.py",
        "src/loadagent/application/realtime/calendar_operations.py",
        "src/loadagent/application/realtime/calendar_history_facts.py",
        "src/loadagent/application/dispatch/interactive.py",
        "src/loadagent/application/dispatch/dispatch_engine.py",
        "src/loadagent/application/planner.py",
        "src/loadagent/domain/packing/layout_refinement.py",
        "src/loadagent/domain/packing/loading_sequence.py",
        "src/loadagent/domain/cargo_geometry.py",
        "src/loadagent/domain/packing/block_space_packing.py",
        "src/loadagent/domain/rules/rule_engine.py",
        "src/loadagent/application/realtime/calendar_plan.py",
        "src/loadagent/presentation/calendar_projection.py",
        "src/loadagent/exports/loading_visualization.py",
        "src/loadagent/exports/precompute_archive.py",
        "src/loadagent/application/realtime/calendar_reservations.py",
        "src/loadagent/application/realtime/calendar_release_timing.py",
        "src/loadagent/application/realtime/calendar_business_ledger.py",
        "src/loadagent/application/realtime/calendar_resource_ledger.py",
        "src/loadagent/application/realtime/calendar_business.py",
        "src/loadagent/domain/business_costs.py",
        "src/loadagent/application/realtime/calendar_resources.py",
        "src/loadagent/application/realtime/calendar_tail_shadow.py",
        "config.json",
    ]
    paths.extend(
        [
            "src/loadagent/" + path
            for path in (
                "application/simulation/enterprise_simulation.py",
                "application/simulation/enterprise_simulation_replay.py",
                "domain/simulation_capacity.py",
                "exports/enterprise_simulation_archive.py",
                "infrastructure/persistence/enterprise_simulation.py",
            )
        ]
    )
    return fingerprint({p: sha256((root / p).read_bytes()).hexdigest() for p in paths})


def capture_history_facts(
    snapshot: dict, input_events: list[dict], *, borrow_streams=False
) -> dict:
    # The synchronous writer compares the entire old prefix and copies every
    # changed/new delta before committing. Its caller may borrow streams only
    # while holding the run lock; other callers retain independent facts.
    copy_stream = (lambda value: value) if borrow_streams else deepcopy
    operations = snapshot["operations"]
    streams = {
        "input_events": [
            {
                "sequence": e["seq"],
                "kind": e["type"],
                "recorded_at": e["recorded_at"],
                "payload": copy_stream(e["payload"]),
            }
            for e in input_events
        ],
        "operation_events": copy_stream(operations["events"]),
    }
    accepted = {
        e["payload"]["event_id"]: e["payload"] for e in input_events if e["type"] == "ACCEPTED"
    }
    applied = {
        e["payload"]["event_id"]: e["payload"] for e in input_events if e["type"] == "APPLIED"
    }
    units_by_order = {}
    for lane, session in snapshot["sessions"].items():
        # A split dispatch removes selected units from the live pending order.
        # Retain its recorded dispatch snapshot as well as the remaining pool;
        # neither a smaller live quantity nor a new ID inferred from it is the
        # original accepted order. This changes observation only, never dispatch.
        recorded_orders = list(session.get("orders", []))
        for dispatch in session.get("dispatches", []):
            recorded_orders.extend(dispatch.get("orders_snapshot", []))
        for order in recorded_orders:
            key = f"{lane}/{order['order_id']}"
            units = units_by_order.setdefault(key, [])
            units.extend(
                f"{lane}/{cid}"
                for cid in order.get("cargo_ids", [])
                if f"{lane}/{cid}" not in units
            )
    assigned, loaded, departed = set(), set(), set()
    for v in operations["vehicles"]:
        assigned.update(v["cargo_ids"])
        loaded.update(v["loaded_cargo_ids"])
        if v["state"] == "DISPATCHED":
            departed.update(v["loaded_cargo_ids"])
    orders = {}
    for row in snapshot["rows"]:
        if row["kind"] != "ORDER_ARRIVAL" or row["event_id"] not in accepted:
            continue
        p, lane = row["payload"], row["lane"]
        identity = f"{lane}/{p['order_id']}"
        units = units_by_order.get(identity, []) if row["event_id"] in applied else []
        input_status = "SENT" if row["event_id"] in applied else "QUEUED"
        a, l, d = (len(set(units) & group) for group in (assigned, loaded, departed))
        quantity = p["quantity"]
        if not 0 <= d <= l <= a <= quantity:
            raise ValueError("历史观察货物单元计数不守恒")
        state = (
            "DISPATCHED"
            if d == quantity
            else "PARTIAL_DISPATCH"
            if d
            else "LOADED"
            if l == quantity
            else "PARTIAL_LOAD"
            if l
            else "ASSIGNED"
            if a
            else "QUEUED"
            if input_status == "QUEUED"
            else "WAITING"
        )
        orders[identity] = {
            "id": identity,
            "order_id": p["order_id"],
            "lane": lane,
            "business_date": row["at"][:10],
            "quantity": quantity,
            "cargo_name": p.get("cargo_name"),
            "dimensions_m": [p["unit_length_m"], p["unit_width_m"], p["unit_height_m"]],
            "unit_weight_kg": p["unit_weight_kg"],
            "fragile": p.get("fragile"),
            "planned_arrival_at": row["at"],
            "accepted_at": accepted[row["event_id"]]["accepted_at"],
            "computed_at": applied.get(row["event_id"], {}).get("computed_at"),
            "input_status": input_status,
            "late_by_seconds": row.get("late_by_seconds"),
            "state": state,
            "cargo_ids": units,
            "assigned_quantity": a,
            "loaded_quantity": l,
            "departed_quantity": d,
            "unassigned_quantity": quantity - a,
            **(
                {"cargo_geometry": deepcopy(p["cargo_geometry"])} if p.get("cargo_geometry") else {}
            ),
        }
    known_units = {cid for order in orders.values() for cid in order["cargo_ids"]}
    if not departed <= loaded <= assigned <= known_units:
        raise ValueError("历史观察包含未接收或未保存来源的装载货物")
    if len([cid for v in operations["vehicles"] for cid in v["cargo_ids"]]) != len(assigned):
        raise ValueError("历史观察重复分配货物单元")
    vehicles, tasks = {}, {}
    for v in operations["vehicles"]:
        identity = v["vehicle_id"]
        vehicles[identity] = {
            "id": identity,
            "lane": v["lane"],
            "vehicle_type_id": v["vehicle_type_id"],
            "arrived_at": v["arrived_at"],
            "state": v["state"],
            "plan_key": v["plan_key"],
            "cargo_ids": deepcopy(v["cargo_ids"]),
            "loaded_cargo_ids": deepcopy(v["loaded_cargo_ids"]),
            "loading_started_at": v.get("loading_started_at"),
            "loaded_at": v.get("loaded_at"),
            "planned_departure_at": v.get("departure_due_at"),
            "departed_at": v.get("departed_at"),
        }
        if not v["plan_key"]:
            continue
        committed = next(
            (
                e["at"]
                for e in operations["events"]
                if e["kind"] == "PLAN_ASSIGNED" and e["vehicle_id"] == identity
            ),
            None,
        )
        task_id = f"{identity}/{v['plan_key']}"
        tasks[task_id] = {
            "id": task_id,
            "vehicle_id": identity,
            "plan_key": v["plan_key"],
            "state": v["state"],
            "committed_at": committed,
            "cargo_ids": deepcopy(v["cargo_ids"]),
            "load_sequences": deepcopy(v["load_sequences"]),
            "loaded_cargo_ids": deepcopy(v["loaded_cargo_ids"]),
            "loading_started_at": v.get("loading_started_at"),
            "loaded_at": v.get("loaded_at"),
            "planned_departure_at": v.get("departure_due_at"),
            "departed_at": v.get("departed_at"),
            "active_load": deepcopy(v.get("active_load")),
            "execution_scope": "SIMULATION",
        }
    missed = [
        {
            "event_id": r["event_id"],
            "kind": r["kind"],
            "planned_at": r["at"],
            "reason": r.get("reason"),
            "business_date": r["at"][:10],
        }
        for r in snapshot["rows"]
        if r["status"] == "MISSED"
    ]
    return {
        "state": {
            "emission_state": snapshot["status"],
            "reason": snapshot["reason"],
            "input_seq": snapshot["seq"],
            "operation_revision": operations["revision"],
            "pending_inputs": sum(r["status"] == "PENDING" for r in snapshot["rows"]),
            "queued_inputs": len(set(accepted) - set(applied)),
            "applied_inputs": len(applied),
            "missed_inputs": missed,
            "observation_state": "OPEN",
            "physical_execution_allowed": False,
            **(
                {
                    "rolling_matching": deepcopy(snapshot["rolling_matching"]),
                    "fixed_tail_shadow": deepcopy(snapshot.get("fixed_tail_shadow", {})),
                }
                if "rolling_matching" in snapshot
                else {}
            ),
        },
        "orders": orders,
        "vehicles": vehicles,
        "tasks": tasks,
        **streams,
    }
