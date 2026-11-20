"""Read completed simulation evidence without constructing a simulation runtime."""

from pathlib import Path

from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.infrastructure.persistence.simulation_archive import SimulationArchiveRepository
from .state_codec import restore_order_money_amounts
from .yard_runtime import LANE_BAYS


def load_completed_replay(database_path: str | Path, simulation_run_id: str) -> dict:
    evidence = SimulationArchiveRepository(database_path, read_only=True).load_completed_evidence(
        simulation_run_id
    )
    run = evidence["run"]
    if (
        run["execution_scope"] != "SIMULATION"
        or run["external_writeback_count"] != 0
        or run["production_release_allowed"]
    ):
        raise RuntimeError("replay_simulation_scope_required")
    raw = evidence["state_snapshot"]["state"]
    if raw["contract_version"] != "loadagent-full-auto-runtime-state-v4":
        raise RuntimeError("replay_state_contract_unsupported")
    if raw.get("fatal_error"):
        raise RuntimeError("replay_fatal_state")
    # A nonempty task requires its persisted task projection, not a reconstructed plan.
    if any(coordinator.get("tasks") for coordinator in raw["coordinators"].values()):
        raise RuntimeError("replay_active_task_projection_unsupported")
    yard = raw["yard"]
    yard_body = {
        "bays": [yard["bays"][lane] for _, _, lane in LANE_BAYS],
        "waiting_queues": {lane: yard["waiting_queues"][lane] for _, _, lane in LANE_BAYS},
        "vehicles": [yard["vehicles"][key] for key in sorted(yard["vehicles"])],
        "execution_scope": "SIMULATION",
        "external_writeback_count": 0,
        "production_release_allowed": False,
    }
    orders = restore_order_money_amounts(raw["orders"])
    snapshot = {
        "status": "COMPLETED",
        "current_virtual_time": raw["current_virtual_time"],
        "last_processed_event_id": raw["last_processed_event_id"],
        "processed_event_count": raw["processed_event_count"],
        "current_candidate_limit": raw["current_candidate_limit"],
        "remaining_event_count": 0,
        "yard": {**yard_body, "state_sha256": canonical_sha256(yard_body)},
        "orders": [orders[key] for key in sorted(orders)],
        "current_cargo": [raw["current_cargo"][key] for key in sorted(raw["current_cargo"])],
        "dispatches": raw["dispatches"],
        "decisions": raw["decisions"],
        "issues": raw["issues"],
        "loading_tasks": [],
        "fatal_error": None,
        "product_label": "RESEARCH_PROTOTYPE",
        "execution_scope": "SIMULATION",
        "external_writeback_count": 0,
        "release_status": "NO_GO_PRODUCTION_AUTOMATION",
        "production_release_allowed": False,
    }
    state_hash = canonical_sha256(snapshot)
    if (
        state_hash != raw["business_state_sha256"]
        or state_hash != evidence["checkpoint"]["payload"]["state_sha256"]
    ):
        raise RuntimeError("replay_business_state_hash_mismatch")
    snapshot["state_sha256"] = state_hash
    actions = evidence["actions"]
    from .replay_inventory_index import build_replay_inventory_index

    inventory = build_replay_inventory_index(
        snapshot, evidence["events"], evidence["action_fact_sequences"]
    )
    projection = {
        "contract_version": "loadagent-operation-action-projection-v1",
        "status": "READY",
        "simulation_run_id": simulation_run_id,
        "after_action_sequence": 0,
        "actions": actions,
        "next_cursor": len(actions),
        "has_more": False,
        "latest_action_sequence": len(actions),
        "latest_fact_sha256": evidence["latest_fact_sha256"],
        "inventory_index": inventory,
    }
    return {
        "snapshot": snapshot,
        "operation_replay": {**projection, "projection_sha256": canonical_sha256(projection)},
        "events": evidence["events"],
        "final_summary": evidence["final_summary"],
        "latest_fact_sha256": evidence["latest_fact_sha256"],
        "fact_count": evidence["fact_count"],
    }
