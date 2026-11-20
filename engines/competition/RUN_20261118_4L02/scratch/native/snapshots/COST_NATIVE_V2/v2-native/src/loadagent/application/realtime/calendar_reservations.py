"""Opt-in, single-bay rolling reservations BEFORE any dispatch consumption.

Old QUEUED dispatches are released facts, never rollback targets. One provisional
single-vehicle plan per lane, <=4 existing vehicle types, no look-ahead orders.
All automatic releases are SIMULATION only, not robot/field authorization.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta

from src.loadagent.application.simulation.state_codec import (
    export_session_state,
    restore_session_state,
)
from src.loadagent.infrastructure.persistence.calendar_history import fingerprint
from .calendar_business import evaluate_vehicle, unit_ledger
from .loading_time_policy import estimate_loading_time
from .calendar_plan import timestamp
from .calendar_release_timing import (
    SETTLE_SECONDS,
    assess_release,
    bay_available_at,
    release_time_check,
)

VERSION = "calendar-rolling-reservations-v1"
BUSY_STATES = {"QUEUED", "LOADING", "LOADED"}
TIMEOUT_REASON = "solver_time_budget_exhausted"


def reservation_matching_status(matching, evaluation):
    """Project the current clone evaluation without changing live session facts.

    Keep the legacy engine reason_code; expose the reservation's computation
    outcome separately. Successful/released evaluations do not inherit old
    timeout fields, because matching comes from a fresh session snapshot.
    """
    result = deepcopy(matching)
    if (
        evaluation.get("status") != "BLOCKED"
        or evaluation.get("proposal")
        or evaluation.get("reason") != TIMEOUT_REASON
        or not result.get("pending_piece_count")
    ):
        return result
    result.update(
        waiting_reason_code="WAITING_FOR_SAFE_PLAN",
        calculation_reason_code=TIMEOUT_REASON,
        search_status="TIMEOUT_INCOMPLETE",
        time_budget_exhausted=True,
        unplaced_feasibility="NOT_PROVEN_INFEASIBLE",
        waiting_reason_detail=(
            "本轮候选求解超时，货物保留待配；需重新计算或调整求解预算。 "
            + (result.get("waiting_reason_detail") or "")
        ).strip(),
    )
    diagnostics = result.setdefault("blocking_diagnostics", {})
    rejections = diagnostics.setdefault("candidate_rejections", [])
    rejections.extend(
        {
            **deepcopy(row),
            "reason_code": TIMEOUT_REASON,
            "unplaced_feasibility": "NOT_PROVEN_INFEASIBLE",
        }
        for row in evaluation.get("diagnostics", [])
        if row.get("search_status") == "TIMEOUT_INCOMPLETE"
    )
    return result


def available_vehicles(operations, lane):
    return [
        deepcopy(v)
        for v in operations["vehicles"]
        if v["lane"] == lane
        and v["state"] == "WAITING"
        and not v["plan_key"]
        and not v["loaded_cargo_ids"]
        and not v.get("active_load")
    ]


def source_fingerprint(session, operations, lane, now):
    state = export_session_state(session)
    # Accepted inputs and fixed operational facts invalidate a provisional plan.
    return fingerprint(
        {
            "version": VERSION,
            "session": state,
            "physical_vehicles": available_vehicles(operations, lane),
            "fixed_tasks": [
                v for v in operations["vehicles"] if v["lane"] == lane and v["state"] in BUSY_STATES
            ],
            "operation_settings": operations.get("settings"),
            "observed_minute": now.isoformat(timespec="minutes"),
        }
    )


def _safe(deep):
    rules = deep.get("post_check") or []
    return (
        not (deep.get("planner_metrics") or {}).get("time_budget_exhausted")
        and deep.get("status") in {"ok", "partial"}
        and len(rules) == 14
        and {r.get("rule_id") for r in rules} == {f"R{i:03}" for i in range(1, 15)}
        and all(r.get("status") in {"pass", "info", "report_only"} for r in rules)
        and not deep.get("rule_fail_count")
        and not deep.get("rule_review_count")
    )


def _proposal_body(value):
    return {k: v for k, v in value.items() if k != "proposal_sha256"}


def verify_proposal(proposal):
    if (
        not isinstance(proposal, dict)
        or proposal.get("phase") != "UNRELEASED"
        or proposal.get("proposal_sha256") != fingerprint(_proposal_body(proposal))
    ):
        raise ValueError("rolling_proposal_tampered_or_released")


def evaluate_reservation(session, operations, lane, rows, now, *, business=False, previous=None):
    """Evaluate on a clone: no cargo/vehicle/task facts are consumed or changed."""
    source = source_fingerprint(session, operations, lane, now)
    clone = restore_session_state(export_session_state(session))
    engine = clone.engine
    if clone.auto_commit or engine.deep_check != "block_space":
        raise ValueError("rolling_session_requires_uncommitted_block_space")
    pending = engine._priority_sort(
        clone.pool.pending(clone.day, clone.hour), clone.day, clone.hour
    )
    forced_ids = {o["order_id"] for o in clone.pool.forced_set(clone.day, clone.hour)}
    physical = available_vehicles(operations, lane)
    diagnostics = []
    candidates = []
    if not pending:
        return {
            "source_sha256": source,
            "status": "IDLE",
            "reason": "no_pending_cargo",
            "proposal": None,
            "candidate_count": 0,
            "diagnostics": [],
        }
    if not physical:
        return {
            "source_sha256": source,
            "status": "WAITING_FOR_VEHICLE",
            "reason": "no_uncommitted_arrived_vehicle",
            "proposal": None,
            "candidate_count": 0,
            "diagnostics": [],
        }
    count = 0
    next_evaluations = []
    if not engine._contract_window_open(clone.hour):
        return {
            "source_sha256": source,
            "status": "BLOCKED",
            "reason": "dispatch_window_closed",
            "proposal": None,
            "candidate_count": 0,
            "diagnostics": [],
        }
    ledger = unit_ledger(rows, now) if business else {}
    bay = bay_available_at(operations, lane, now) if business else None
    payloads = {
        f"{lane}/{cid}": r["payload"]
        for r in rows
        if r["kind"] == "ORDER_ARRIVAL"
        and r["lane"] == lane
        and r.get("accepted_at")
        and timestamp(r["accepted_at"]) <= now
        and timestamp(r["at"]) <= now
        for cid in r["payload"].get("cargo_ids", [])
    }
    if business:

        def deadline(order):
            entries = [ledger.get(f"{lane}/{cid}") for cid in order.get("cargo_ids", [])]
            return min((timestamp(e[1]["dispatch_deadline_at"]) for e in entries if e), default=now)

        pending.sort(key=deadline)  # Stable existing priority within equal exact deadlines.
        earliest = deadline(pending[0])
        urgent_group = [o for o in pending if deadline(o) == earliest]
        accepted = [
            timestamp(r["accepted_at"])
            for r in rows
            if r["kind"] == "ORDER_ARRIVAL"
            and r["lane"] == lane
            and r.get("accepted_at")
            and timestamp(r["accepted_at"]) <= now
            and timestamp(r["at"]) <= now
        ]
        settle_until = max(accepted, default=now) + timedelta(seconds=SETTLE_SECONDS)
    templates = {v["vehicle_type_id"]: v for v in engine.fleet}
    for type_index, type_id in enumerate(sorted({v["vehicle_type_id"] for v in physical})):
        if type_index >= 4:
            diagnostics.append({"reason": "bounded_four_type_limit"})
            break
        if type_id not in templates or not engine.vehicle_availability.get(type_id, 0):
            continue
        option = engine._make_vehicle_option([templates[type_id]])
        groups = [pending]
        # Only one additional earliest-deadline group, and only after a late merge.
        needs_split = False
        for group_index in range(2 if business else 1):
            if group_index:
                if not needs_split or len(urgent_group) == len(pending):
                    break
                groups.append(urgent_group)
            selected, _, _ = engine._fill(groups[group_index], option, clone.day)
            if not selected:
                continue
            count += 1
            candidate = engine._evaluate_option(selected, option, clone.day)
            deep = candidate.get("deep_check") or {}
            if not _safe(deep) or not candidate.get("safety_verified"):
                diagnostic = {"vehicle_type_id": type_id, "reason": "geometry_or_rule_risk"}
                if candidate.get("search_status") == "TIMEOUT_INCOMPLETE":
                    diagnostic.update(
                        reason=TIMEOUT_REASON,
                        search_status="TIMEOUT_INCOMPLETE",
                        time_budget_exhausted=True,
                    )
                diagnostics.append(diagnostic)
                continue
            records = deepcopy(deep.get("result_records") or [])
            if not records or len({r["cargo_id"] for r in records}) != len(records):
                diagnostics.append({"vehicle_type_id": type_id, "reason": "invalid_piece_identity"})
                continue
            due_count = sum(
                int(n)
                for oid, n in (candidate.get("loaded_quantities") or {}).items()
                if oid in forced_ids
            )
            forced = due_count > 0
            triggered = (
                max(candidate.get("volume_utilization", 0), candidate.get("weight_utilization", 0))
                >= engine.dispatch_utilization
            )
            gate_ok, gate_reason = engine._passes_gate(candidate)
            if not business and not forced and (not triggered or not gate_ok):
                diagnostics.append(
                    {"vehicle_type_id": type_id, "reason": gate_reason or "trigger_below_threshold"}
                )
                continue
            compatible = [v for v in physical if v["vehicle_type_id"] == type_id]
            for vehicle in compatible:
                money = {
                    "scope": "SIMULATION_FIXTURE_NOT_ENTERPRISE_CALIBRATED",
                    "allowed": True,
                    "spread_yuan": candidate.get("benefit", 0),
                }
                timing = None
                if business:
                    trial = deepcopy(vehicle)
                    trial["cargo_ids"] = [f"{lane}/{r['cargo_id']}" for r in records]
                    trial["cargo_timing"] = {
                        cid: estimate_loading_time(payloads.get(cid), operations["settings"])
                        for cid in trial["cargo_ids"]
                    }
                    money = evaluate_vehicle(
                        trial, rows, now, operations["settings"], ledger=ledger
                    )
                    if not money["allowed"] and money["status"] != "BELOW_3000_WAIT":
                        diagnostics.append(
                            {
                                "vehicle_id": vehicle["vehicle_id"],
                                "reason": "business_" + money["status"],
                            }
                        )
                        continue
                    deadlines = {
                        cid: ledger[cid][1]["dispatch_deadline_at"]
                        for cid in trial["cargo_ids"]
                        if cid in ledger
                    }
                    timing = assess_release(
                        trial["cargo_timing"],
                        deadlines,
                        bay,
                        now,
                        operations["settings"],
                        settle_until=settle_until,
                        triggered=triggered,
                        money=money,
                        lane=lane,
                        operations=operations,
                    )
                    if timing["status"] == "BLOCKED":
                        diagnostics.append(
                            {"vehicle_id": vehicle["vehicle_id"], "reason": timing["reason"]}
                        )
                        continue
                    if not gate_ok:
                        # A profitable V2 ticket still needs the ordinary per-car
                        # gate until its own latest safe loading start. Schedule
                        # that exact boundary instead of retrying at the next scan.
                        timing["release_not_before"] = max(
                            timestamp(timing["release_not_before"]),
                            timestamp(timing["latest_start_at"]),
                        ).isoformat()
                    needs_split = needs_split or timing["status"] == "LATE_BEST_EFFORT"
                    # Economic permission at the *known projected start*, with the same received ledger.
                    if not money["allowed"]:
                        start = max(
                            timestamp(timing["release_not_before"]),
                            timestamp(timing["bay_available_at"]),
                            now,
                        )
                        projected_money = evaluate_vehicle(
                            trial, rows, start, operations["settings"], ledger=ledger
                        )
                        if not projected_money["allowed"]:
                            continue
                    ready = timestamp(timing["release_not_before"])
                    if ready > now:
                        next_evaluations.append(ready)
                    urgent_count = sum(
                        1
                        for cid in trial["cargo_ids"]
                        if cid in ledger
                        and timestamp(ledger[cid][1]["dispatch_deadline_at"]) == earliest
                    )
                    score = [
                        int(urgent_count > 0),
                        int(timing["status"] == "ON_TIME"),
                        -timing["predicted_lateness_seconds"],
                        float(money["spread_yuan"]),
                        len(records),
                        max(
                            candidate.get("volume_utilization", 0),
                            candidate.get("weight_utilization", 0),
                        ),
                    ]
                    forced = now >= timestamp(timing["latest_start_at"])
                else:
                    score = [
                        due_count,
                        float(money.get("spread_yuan") or 0),
                        len(records),
                        max(
                            candidate.get("volume_utilization", 0),
                            candidate.get("weight_utilization", 0),
                        ),
                    ]
                proposal = {
                    "phase": "UNRELEASED",
                    "lane": lane,
                    "source_sha256": source,
                    "physical_vehicle_id": vehicle["vehicle_id"],
                    "vehicle_type_id": type_id,
                    "orders": deepcopy(candidate["orders"]),
                    "records": records,
                    "records_sha256": fingerprint(records),
                    "post_check": deepcopy(deep["post_check"]),
                    "forced": forced,
                    "score": score,
                    "economics": deepcopy(money),
                    "production_release_allowed": False,
                }
                if timing:
                    proposal["release_timing"] = deepcopy(timing)
                    proposal["candidate_group"] = (
                        "EARLIEST_DEADLINE_SPLIT" if group_index else "MERGED"
                    )
                proposal["proposal_sha256"] = fingerprint(proposal)
                candidates.append(proposal)
    # Stable tie order prevents churn without inventing switching-cost parameters.
    candidates.sort(key=lambda p: p["physical_vehicle_id"])
    selected = max(candidates, key=lambda p: tuple(p["score"])) if candidates else None
    if selected and previous:
        stable = next(
            (
                p
                for p in candidates
                if p["physical_vehicle_id"] == previous.get("physical_vehicle_id")
                and p["records_sha256"] == previous.get("records_sha256")
                and p["score"] == selected["score"]
            ),
            None,
        )
        if stable:
            selected = stable
    result = {
        "source_sha256": source,
        "status": "RESERVED" if selected else "BLOCKED",
        "reason": "best_current_single_vehicle" if selected else "no_eligible_current_candidate",
        "proposal": selected,
        "candidate_count": count,
        "diagnostics": diagnostics,
        "next_evaluation_at": min(next_evaluations).isoformat() if next_evaluations else None,
    }
    if selected is None and any(
        row.get("search_status") == "TIMEOUT_INCOMPLETE" for row in diagnostics
    ):
        result.update(
            reason=TIMEOUT_REASON,
            search_status="TIMEOUT_INCOMPLETE",
            time_budget_exhausted=True,
        )
    return result


def release_reservation(session, proposal, operations, lane, now):
    """Return a committed clone or a refusal; live state remains caller-owned.

    At the release boundary re-evaluate with the SAME production engine, require
    identical geometry and piece/vehicle conservation, then bind physical ID.
    Caller journals the clone before adopting it. No old dispatch is removed.
    """
    verify_proposal(proposal)
    if proposal["source_sha256"] != source_fingerprint(session, operations, lane, now):
        return None, {"status": "RELEASE_BLOCKED", "reason": "source_changed"}
    if any(v["lane"] == lane and v["state"] in BUSY_STATES for v in operations["vehicles"]):
        return None, {"status": "RELEASE_BLOCKED", "reason": "bay_busy"}
    time_reason = release_time_check(proposal, now)
    if time_reason:
        return None, {"status": "RELEASE_BLOCKED", "reason": time_reason}
    physical = available_vehicles(operations, lane)
    if proposal["physical_vehicle_id"] not in {v["vehicle_id"] for v in physical}:
        return None, {"status": "RELEASE_BLOCKED", "reason": "physical_vehicle_unavailable"}
    clone = restore_session_state(export_session_state(session))
    if clone.auto_commit:
        raise ValueError("rolling_release_auto_commit_forbidden")
    before = clone.pool.piece_conservation()
    vehicle_before = deepcopy(clone.engine.vehicle_availability)
    templates = {v["vehicle_type_id"]: v for v in clone.engine.fleet}
    option = clone.engine._make_vehicle_option([templates[proposal["vehicle_type_id"]]])
    dispatch_before = len(clone.dispatches)
    clone.engine._dispatch(
        clone.day,
        clone.hour,
        clone.pool,
        deepcopy(proposal["orders"]),
        clone.decision_log,
        clone.dispatches,
        forced=proposal["forced"],
        vehicle_option=option,
    )
    if len(clone.dispatches) != dispatch_before + 1:
        return None, {"status": "RELEASE_BLOCKED", "reason": "commit_refused"}
    dispatch = clone.dispatches[-1]
    deep = dispatch.get("deep_check") or {}
    if (
        not _safe(deep)
        or fingerprint(deep.get("result_records") or []) != proposal["records_sha256"]
        or not dispatch.get("safety_verified")
    ):
        return None, {"status": "RELEASE_BLOCKED", "reason": "release_geometry_changed"}
    after = clone.pool.piece_conservation()
    ids = {r["cargo_id"] for r in proposal["records"]}
    if (
        before["pending"] - after["pending"] != len(ids)
        or after["dispatched"] - before["dispatched"] != len(ids)
        or before["arrived"] != after["arrived"]
    ):
        raise ValueError("rolling_release_piece_conservation_failed")
    for type_id, n in vehicle_before.items():
        if clone.engine.vehicle_availability[type_id] != n - (
            type_id == proposal["vehicle_type_id"]
        ):
            raise ValueError("rolling_release_vehicle_conservation_failed")
    dispatch["physical_vehicle_ids"] = [proposal["physical_vehicle_id"]]
    dispatch["rolling_release"] = {
        "proposal_sha256": proposal["proposal_sha256"],
        "source_sha256": proposal["source_sha256"],
        "released_at": now.isoformat(),
        "economics": deepcopy(proposal["economics"]),
        "release_timing": deepcopy(proposal.get("release_timing")),
        "production_release_allowed": False,
    }
    return clone, {
        "status": "RELEASED",
        "dispatch_id": dispatch["dispatch_id"],
        "physical_vehicle_id": proposal["physical_vehicle_id"],
        "proposal_sha256": proposal["proposal_sha256"],
        "piece_count": len(ids),
    }


class ReservationBook:
    """Append-only audit with replaceable *unreleased* lane head; no resource pool."""

    def __init__(self):
        self.data = {
            "contract_version": VERSION,
            "revision": 0,
            "lanes": {},
            "events": [],
            "production_release_allowed": False,
        }

    def snapshot(self):
        return deepcopy(self.data)

    def apply(self, event):
        if event["sequence"] != self.data["revision"] + 1:
            raise ValueError("rolling_reservation_event_gap")
        head = deepcopy(event["head"])
        if head.get("proposal"):
            verify_proposal(head["proposal"])
        self.data["revision"] = event["sequence"]
        self.data["lanes"][event["lane"]] = head
        self.data["events"].append(deepcopy(event))

    def observed_event(self, lane, evaluation, now):
        previous = self.data["lanes"].get(lane) or {}
        if (
            previous.get("source_sha256") == evaluation["source_sha256"]
            and (previous.get("proposal") or {}).get("proposal_sha256")
            == (evaluation.get("proposal") or {}).get("proposal_sha256")
            and previous.get("next_evaluation_at") == evaluation.get("next_evaluation_at")
            and previous.get("status") == evaluation.get("status")
            and previous.get("reason") == evaluation.get("reason")
            and previous.get("search_status") == evaluation.get("search_status")
            and previous.get("diagnostics") == evaluation.get("diagnostics")
        ):
            return None
        head = deepcopy(evaluation)
        head["version"] = int(previous.get("version", 0)) + 1
        old, new = previous.get("proposal"), head.get("proposal")
        # Previous hash remains in the audit even after replacement.
        head["previous_proposal_sha256"] = old.get("proposal_sha256") if old else None
        kind = (
            "RESERVATION_REPLACED"
            if old
            and new
            and (
                old["physical_vehicle_id"] != new["physical_vehicle_id"]
                or old["records_sha256"] != new["records_sha256"]
            )
            else "RESERVATION_EVALUATED"
        )
        return {
            "sequence": self.data["revision"] + 1,
            "kind": kind,
            "lane": lane,
            "at": now.isoformat(),
            "head": head,
        }

    def released_event(self, lane, release, now):
        previous = self.data["lanes"][lane]
        return {
            "sequence": self.data["revision"] + 1,
            "kind": "RESERVATION_RELEASED",
            "lane": lane,
            "at": now.isoformat(),
            "release": deepcopy(release),
            "head": {
                "version": previous["version"],
                "source_sha256": None,
                "status": "RELEASED",
                "proposal": None,
                "last_release": deepcopy(release),
            },
        }
