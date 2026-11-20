"""Read-only calendar history projections from committed saved observation prefixes."""

from __future__ import annotations

from datetime import datetime

from src.loadagent.infrastructure.persistence.calendar_history import (
    CalendarHistoryError,
    SavedCalendarHistory,
    apply_delta,
    empty_facts,
)


def sequence_at(run: SavedCalendarHistory, observed_at: str) -> int:
    try:
        instant = datetime.fromisoformat(observed_at)
        if instant.tzinfo is None:
            raise ValueError("timezone required")
    except (ValueError, TypeError) as exc:
        raise CalendarHistoryError("回看时间必须包含日期、时间和时区。") from exc
    return max(
        (r["seq"] for r in run.observations if datetime.fromisoformat(r["observed_at"]) <= instant),
        default=0,
    )


def replay_prefix(run: SavedCalendarHistory, seq: int, business_date: str) -> dict:
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= len(run.observations):
        raise CalendarHistoryError("实时历史观察序号无效，未改用终点。")
    if business_date not in run.metadata["business_dates"]:
        raise CalendarHistoryError("指定业务日期不属于该运行，未切换版本。")
    facts = empty_facts()
    for item in run.observations[:seq]:
        apply_delta(facts, item["delta"])
    orders = [o for o in facts["orders"].values() if o["business_date"] == business_date]
    # Counts remain date-bound; fleet/tasks cover the selected run, as explicitly labelled in UI.
    quantity = sum(o["quantity"] for o in orders)
    loaded = sum(o["loaded_quantity"] for o in orders)
    departed = sum(o["departed_quantity"] for o in orders)
    assigned = sum(o["assigned_quantity"] for o in orders)
    if not 0 <= departed <= loaded <= assigned <= quantity:
        raise CalendarHistoryError("实时历史订单计数不守恒，已阻断显示。")
    point = run.observations[seq - 1] if seq else None
    return {
        "run_id": run.metadata["run_id"],
        "business_date": business_date,
        "observation_seq": seq,
        "observed_at": point["observed_at"] if point else None,
        "source_input_seq": point["input_seq"] if point else 0,
        "source_operation_revision": point["operation_revision"] if point else 0,
        "is_latest_saved": seq == len(run.observations),
        "observation_complete": False,
        "orders": orders,
        "vehicles": list(facts["vehicles"].values()),
        "tasks": list(facts["tasks"].values()),
        "input_events": facts["input_events"],
        "operation_events": facts["operation_events"],
        "state": facts["state"],
        "counts": {
            "orders": len(orders),
            "received_pieces": quantity,
            "assigned_pieces": assigned,
            "loaded_pieces": loaded,
            "departed_pieces": departed,
            "not_departed_pieces": quantity - departed,
        },
        "missed_inputs": [
            r
            for r in facts["state"].get("missed_inputs", [])
            if r["business_date"] == business_date
        ],
    }


def latest_view(run: SavedCalendarHistory, business_date: str) -> dict:
    return replay_prefix(run, len(run.observations), business_date)
