from __future__ import annotations

from collections.abc import Callable

import pandas as pd


def _used_volume(candidate: dict) -> float:
    result_df = candidate.get("result_df")
    if result_df is None or result_df.empty:
        return 0.0
    return float(
        (
            pd.to_numeric(result_df.get("dim_x", 0), errors="coerce").fillna(0)
            * pd.to_numeric(result_df.get("dim_y", 0), errors="coerce").fillna(0)
            * pd.to_numeric(result_df.get("dim_z", 0), errors="coerce").fillna(0)
        ).sum()
    )


def _stage_key(state: dict) -> tuple:
    candidate = state["candidate"]
    return (
        len(candidate.get("result_df", [])),
        _used_volume(candidate),
        tuple(candidate.get("score", ())),
    )


def _actual_vehicle_ids(candidate: dict, evaluated_vehicle_ids: list[str]) -> list[str]:
    metrics = candidate.get("metrics", {})
    if "selected_vehicle_id" in metrics:
        selected = metrics.get("selected_vehicle_id")
        if selected in ("", None):
            return []
        return [item for item in str(selected).split(",") if item]
    return evaluated_vehicle_ids


def search_vehicle_combinations(
    vehicle_df: pd.DataFrame,
    evaluate: Callable[[pd.DataFrame], dict],
    beam_width: int = 3,
    max_vehicles: int | None = None,
) -> dict:
    if isinstance(beam_width, bool) or not isinstance(beam_width, int) or beam_width < 1:
        return {
            "status": "blocked",
            "errors": ["vehicle_search.beam_width must be >= 1"],
            "warnings": [],
            "best": None,
            "audit": [],
            "combination_count": 0,
        }
    if "vehicle_id" not in vehicle_df.columns:
        return {
            "status": "blocked",
            "errors": ["vehicle_id is required"],
            "warnings": [],
            "best": None,
            "audit": [],
            "combination_count": 0,
        }
    if vehicle_df["vehicle_id"].duplicated().any():
        return {
            "status": "blocked",
            "errors": ["vehicle_id must be unique"],
            "warnings": [],
            "best": None,
            "audit": [],
            "combination_count": 0,
        }
    limit = len(vehicle_df) if max_vehicles is None else max_vehicles
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return {
            "status": "blocked",
            "errors": ["vehicle_search.max_vehicles must be >= 1"],
            "warnings": [],
            "best": None,
            "audit": [],
            "combination_count": 0,
        }

    rows = vehicle_df.reset_index(drop=True)
    beam = [{"indices": (), "placed": 0, "candidate": None, "audit_index": None}]
    terminal = []
    rejected_states = []
    audit = []
    combination_count = 0

    for depth in range(1, min(limit, len(rows)) + 1):
        expanded = []
        for state in beam:
            for index in range(len(rows)):
                if index in state["indices"]:
                    continue
                indices = state["indices"] + (index,)
                candidate = evaluate(rows.iloc[list(indices)].reset_index(drop=True))
                combination_count += 1
                placed = len(candidate.get("result_df", []))
                vehicle_ids = rows.iloc[list(indices)]["vehicle_id"].astype(str).tolist()
                item = {
                    "vehicle_ids": vehicle_ids,
                    "evaluated_vehicle_ids": vehicle_ids,
                    "actual_vehicle_ids": _actual_vehicle_ids(candidate, vehicle_ids),
                    "depth": depth,
                    "placed": placed,
                    "unplaced": len(candidate.get("unplaced_df", [])),
                    "score": candidate.get("score", ()),
                    "post_check": candidate.get("post_check", []),
                    "decision": "expanded",
                    "rejected_reason": "",
                    "selected": False,
                }
                audit.append(item)
                next_state = {
                    "indices": indices,
                    "placed": placed,
                    "candidate": candidate,
                    "audit_index": len(audit) - 1,
                }

                if candidate.get("fail_count", 0):
                    audit[next_state["audit_index"]].update(
                        decision="rejected", rejected_reason="hard_rule_fail"
                    )
                    rejected_states.append(next_state)
                elif placed <= state["placed"]:
                    audit[next_state["audit_index"]].update(
                        decision="rejected", rejected_reason="no_progress"
                    )
                    rejected_states.append(next_state)
                elif len(candidate.get("unplaced_df", [])) == 0:
                    audit[next_state["audit_index"]]["decision"] = "completed"
                    terminal.append(next_state)
                else:
                    expanded.append(next_state)

        if not expanded:
            break
        expanded.sort(key=_stage_key, reverse=True)
        beam = expanded[:beam_width]
        kept = {state["indices"] for state in beam}
        for state in expanded:
            decision = "kept" if state["indices"] in kept else "beam_pruned"
            item = audit[state["audit_index"]]
            item["decision"] = decision
            if decision == "beam_pruned":
                item["rejected_reason"] = "beam_width"

    terminal.extend(state for state in beam if state["candidate"] is not None)
    terminal = list({state["indices"]: state for state in terminal}.values())
    safe_states = [state for state in terminal if not state["candidate"].get("fail_count", 0)]
    best_state = (
        max(safe_states, key=lambda state: tuple(state["candidate"].get("score", ())))
        if safe_states
        else None
    )
    status = "ok"
    errors = []
    if best_state is None and rejected_states:
        best_state = max(
            rejected_states,
            key=lambda state: tuple(state["candidate"].get("score", ())),
        )
        status = "blocked"
        errors = ["vehicle_search_all_candidates_rejected"]
    elif best_state is None:
        status = "blocked"
        errors = ["vehicle_search_no_candidate"]
    if best_state is not None:
        audit[best_state["audit_index"]]["selected"] = True
    return {
        "status": status,
        "errors": errors,
        "warnings": [],
        "best": best_state["candidate"] if best_state else None,
        "audit": audit,
        "combination_count": combination_count,
    }
