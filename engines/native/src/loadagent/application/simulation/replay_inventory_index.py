"""Compact inventory lookup bound to already verified archive fact order."""

from __future__ import annotations


def build_replay_inventory_index(
    snapshot: dict, events: list[dict], action_fact_sequences: list[int]
) -> dict:
    orders = snapshot["orders"]
    order_index = {row["order_id"]: i for i, row in enumerate(orders)}
    lanes = sorted({str(row.get("lane") or row.get("destination") or "") for row in orders})
    lane_index = {lane: i for i, lane in enumerate(lanes)}
    cargo = snapshot["current_cargo"]
    states = {"READY": 1, "LOADED": 2, "LOCKED": 3, "DISPATCHED": 4}
    unknown = {row["status"] for row in cargo} - states.keys()
    if unknown:
        raise RuntimeError("replay_inventory_state_unsupported:" + ",".join(sorted(unknown)))
    points = []
    for fact in events:
        event = fact["payload"]
        kind = event["event_type"]
        order_id = (
            event["entity_id"] if kind == "ORDER_ARRIVED" else event["payload"].get("order_id")
        )
        index = order_index.get(order_id, -1)
        if kind in {"ORDER_ARRIVED", "CARGO_READY"} and index < 0:
            raise RuntimeError("replay_inventory_order_missing")
        points.append([fact["sequence"], event["simulated_at"], kind, index])
    return {
        "contract_version": "loadagent-replay-inventory-v1",
        "lanes": lanes,
        "orders": [
            [
                row["order_id"],
                lane_index[str(row.get("lane") or row.get("destination") or "")],
                int(row["quantity"]),
            ]
            for row in orders
        ],
        "cargo_ids": [row["cargo_id"] for row in cargo],
        "cargo_order_indices": [order_index[row["order_id"]] for row in cargo],
        "final_cargo_states": "".join(str(states[row["status"]]) for row in cargo),
        "vehicle_ids": [row["vehicle_id"] for row in snapshot["yard"]["vehicles"]],
        "event_points": points,
        "action_fact_sequences": action_fact_sequences,
        "start_at": points[0][1] if points else snapshot["current_virtual_time"],
        "end_at": snapshot["current_virtual_time"],
    }
