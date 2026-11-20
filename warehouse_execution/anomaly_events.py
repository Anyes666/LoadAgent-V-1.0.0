"""Additional replayable transitions for warehouse exception handling."""

from .admission import require

AUDIT_EVENTS = {
    "RECEIVING_WAIT", "INTAKE_HELD", "ORDER_INCOMPLETE", "B2_CAPACITY_WAIT",
    "INPUT_DUPLICATE", "INPUT_CONFLICT", "INPUT_LATE", "B2_PICKUP_DELAYED",
}


def apply_exception(view, event):
    kind, data = event["kind"], event["data"]
    pid, task, now = event["piece_id"], event["task_id"], event["at"]
    row = view["pieces"].get(pid)
    if kind in AUDIT_EVENTS:
        if kind == "RECEIVING_WAIT":
            require(view["leases"].get("RECEIVING") == data["holder"] != pid and
                    row["external"] == "EXTERNAL_PENDING", "RECEIVING_WAIT_WITHOUT_OCCUPANCY")
        if kind in {"B2_CAPACITY_WAIT", "B2_PICKUP_DELAYED"}:
            require(view["leases"].get("B2") == data["holder"], "B2_WAIT_WITHOUT_OCCUPANCY")
        if kind == "B2_PICKUP_DELAYED":
            require(row["physical"] == "IN_B2" and view["b2"][pid]["status"] == "OCCUPIED" and
                    data["revised_pickup"] > data["original_pickup"], "B2_DELAY_NOT_OCCUPIED")
        if kind == "INTAKE_HELD":
            require(row["physical"] is None and row["external"] == "EXTERNAL_MANUAL" and
                    data["gross_kg"] > data["limit_kg"], "INVALID_INTAKE_HOLD")
        if kind == "ORDER_INCOMPLETE":
            require(data["missing_piece_ids"] and all(item not in view["pieces"] for item in data["missing_piece_ids"]),
                    "ORDER_ALREADY_COMPLETE")
        if kind.startswith("INPUT_"):
            previous = view["source_inputs"].get(data["source_event_id"])
            if kind == "INPUT_LATE":
                require(previous is None and data["occurred_at"] < now,"INPUT_NOT_LATE")
            else:
                require(previous is not None and (previous == data["input_sha256"]) == (kind == "INPUT_DUPLICATE"),
                        "INVALID_INPUT_RETRY_DISPOSITION")
        key = f"{kind}:{pid}"
        audit = view.setdefault("anomalies", {})
        require(key not in audit, "DUPLICATE_ANOMALY_OBSERVATION")
        audit[key] = {**data, "at": now}
        return
    if kind == "STORAGE_QUARANTINED":
        require(row["physical"] == "STORED" and row["position"] == data["position"] and
                view["leases"].get("SLOT:" + row["position"]) == pid, "INVALID_QUARANTINE_POSITION")
        row.update(physical="ISOLATED", quarantine_reason=data["reason"])
        return
    if kind not in {"B2_CANCEL_REQUESTED","B2_REDIRECT_CONFIRMED","B2_ABORT_CONFIRMED","TASK_ABORTED"}:
        raise ValueError("UNKNOWN_EVENT:" + kind)
    reservation = view["b2"][pid]
    active_task = view["tasks"][task]
    require(active_task["status"] == "RUNNING" and active_task["piece_id"] == pid,
            "ABORT_TASK_NOT_RUNNING")
    require(view["leases"].get("B2") == pid and view["leases"].get(data["corridor"]) == task and
            view["leases"].get("FL-01") == task, "ABORT_LEASE_NOT_HELD")
    slot = data["slot"]
    require(view["leases"].get("SLOT:" + slot) == pid, "ABORT_DESTINATION_NOT_RESERVED")
    if kind == "B2_CANCEL_REQUESTED":
        require(reservation["status"] == "IN_TRANSIT" and row["physical"] == "MOVING" and
                row["position"] == "FL-01", "B2_CANCEL_NOT_IN_TRANSIT")
        reservation.update(status="CANCELLING", cancellation_requested_at=now, redirected_to=slot)
    elif kind == "B2_REDIRECT_CONFIRMED":
        require(reservation["status"] == "CANCELLING" and reservation["redirected_to"] == slot and
                row["physical"] == "MOVING" and row["position"] == "FL-01" and
                "redirect_confirmed_at" not in reservation, "B2_REDIRECT_NOT_VALID")
        reservation["redirect_confirmed_at"] = now
    elif kind == "B2_ABORT_CONFIRMED":
        require(reservation["status"] == "CANCELLING" and reservation["redirected_to"] == slot and
                "redirect_confirmed_at" in reservation and row["physical"] == "STORED" and
                row["position"] == slot, "B2_ABORT_BEFORE_RESTORAGE")
        reservation.update(status="CANCELLED", released_at=now)
    else:
        require(reservation["status"] == "CANCELLED", "TASK_ABORT_BEFORE_CONFIRMATION")
        active_task.update(status="ABORTED", completed_at=now)

