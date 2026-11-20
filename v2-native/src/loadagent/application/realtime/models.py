from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class RealtimePlanEvent:
    event_id: str
    at: datetime
    kind: str
    payload: dict[str, Any]
    idempotency_key: str
    sequence: int


@dataclass(frozen=True)
class RealtimePlan:
    simulation_run_id: str
    business_date: str
    lane_id: str
    events: tuple[RealtimePlanEvent, ...]


def parse_plan(raw: dict[str, Any], run_id: str | None = None) -> RealtimePlan:
    if raw.get("contract_version", "realtime-plan-v1") != "realtime-plan-v1":
        raise ValueError("realtime_plan_version_invalid")
    rid = str(raw.get("simulation_run_id") or run_id or "").strip()
    if not rid or run_id and rid != run_id:
        raise ValueError("simulation_run_id_invalid")
    date = str(raw.get("business_date") or "").strip()
    lane = str(raw.get("lane_id") or "").strip()
    if not date or not lane:
        raise ValueError("realtime_plan_identity_required")
    events = []
    seen = set()
    for seq, item in enumerate(raw.get("events") or [], 1):
        eid = str(item.get("event_id") or "").strip()
        kind = str(item.get("kind") or "").upper()
        if not eid or eid in seen:
            raise ValueError("realtime_plan_event_id_duplicate")
        if kind not in {"ORDER_ARRIVAL", "VEHICLE_ARRIVAL"}:
            raise ValueError("realtime_plan_event_kind_invalid")
        at = datetime.fromisoformat(str(item.get("at")))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        idem = str(item.get("idempotency_key") or eid).strip()
        events.append(RealtimePlanEvent(eid, at, kind, dict(item.get("payload") or {}), idem, seq))
        seen.add(eid)
    return RealtimePlan(
        rid, date, lane, tuple(sorted(events, key=lambda e: (e.at, e.sequence, e.event_id)))
    )
