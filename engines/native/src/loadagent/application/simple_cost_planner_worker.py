"""Killable subprocess boundary for one real Planner candidate call."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import inspect
import json
from pathlib import Path
import pickle

import pandas as pd

import src.loadagent.application.planner as planner_module
from src.loadagent.application.planner import run_planning


_AUDIT_COUNT_FIELDS = (
    "r006_unload_block_event_count",
    "r006_unload_block_cargo_count",
    "r006_unload_block_vehicle_count",
    "r006_relay_success_event_count",
    "r006_relay_success_cargo_count",
)
_R006_AUDIT_PATCH_ACTIVE = False


def _checkpoint_path(output_path: Path) -> Path:
    return output_path.with_name("planner_safe_checkpoint.pkl")


def _checkpoint_result(candidate: dict) -> dict | None:
    result_df = candidate.get("result_df")
    unplaced_df = candidate.get("unplaced_df")
    post_check = candidate.get("post_check")
    if (
        not isinstance(result_df, pd.DataFrame)
        or result_df.empty
        or not isinstance(unplaced_df, pd.DataFrame)
        or not isinstance(post_check, list)
        or int(candidate.get("fail_count") or 0) != 0
    ):
        return None
    status = (
        "needs_review"
        if int(candidate.get("warn_count") or 0) > 0
        else "partial"
        if not unplaced_df.empty
        else "ok"
    )
    raw = candidate.get("raw") if isinstance(candidate.get("raw"), dict) else {}
    return {
        "status": status,
        "errors": list(candidate.get("errors") or []),
        "warnings": list(candidate.get("warnings") or []),
        "result_df": result_df.copy(),
        "unplaced_df": unplaced_df.copy(),
        "post_check": list(post_check),
        "metrics": dict(candidate.get("metrics") or {}),
        "candidate_audit": raw.get("candidate_audit", []),
        "elapsed": 0.0,
        "completed_post_check": True,
        "safe_incumbent_found": True,
        "unchecked_incumbents_returned": 0,
    }


def _write_checkpoint(path: Path, result: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as stream:
        pickle.dump(
            {"ok": True, "result": result, "safe_checkpoint": True},
            stream,
            protocol=pickle.HIGHEST_PROTOCOL,
        )
    temporary.replace(path)


@contextmanager
def capture_safe_planner_checkpoint(output_path: Path):
    """Publish only full-input candidates that already completed RuleEngine post-check."""
    checkpoint_path = _checkpoint_path(output_path)
    checkpoint_path.unlink(missing_ok=True)
    original = planner_module._run_vehicle_candidate
    full_cargo_ids: set[str] | None = None
    best_score = None

    def checkpointing_candidate(cargo_df, *args, **kwargs):
        nonlocal full_cargo_ids, best_score
        candidate = original(cargo_df, *args, **kwargs)
        current_ids = set(cargo_df["cargo_id"].astype(str))
        if full_cargo_ids is None:
            full_cargo_ids = current_ids
        if current_ids != full_cargo_ids:
            return candidate
        result = _checkpoint_result(candidate)
        score = candidate.get("score")
        if result is not None and (best_score is None or score > best_score):
            _write_checkpoint(checkpoint_path, result)
            best_score = score
        return candidate

    planner_module._run_vehicle_candidate = checkpointing_candidate
    try:
        yield checkpoint_path
    finally:
        planner_module._run_vehicle_candidate = original


def _new_worker_audit() -> dict:
    return {
        "audit_source": "blockspace_worker_sidecar",
        "capture_requested": True,
        "capture_completed": False,
        "audit_evidence_valid": True,
        "audit_error_code": "",
        "solver_calls": [],
        **{field: 0 for field in _AUDIT_COUNT_FIELDS},
    }


def _mark_audit_invalid(audit: dict, error_code: str) -> None:
    audit["audit_evidence_valid"] = False
    if not audit.get("audit_error_code"):
        audit["audit_error_code"] = error_code
    for field in _AUDIT_COUNT_FIELDS:
        audit[field] = None


def _audit_identifier(value: object) -> str:
    if value is None:
        raise ValueError("missing audit identifier")
    text = str(value)
    if not text or text in {"nan", "<NA>"}:
        raise ValueError("missing audit identifier")
    return text


def _best_effort_snapshot_inputs(args: tuple, kwargs: dict) -> tuple[dict | None, str]:
    try:
        cargo_df = args[0] if args else kwargs["cargo_df"]
        vehicle_row = args[1] if len(args) > 1 else kwargs["vehicle_row"]
        input_cargo_ids = [_audit_identifier(value) for value in cargo_df["cargo_id"].tolist()]
        vehicle_value = vehicle_row.get("vehicle_id")
        vehicle_id = _audit_identifier(vehicle_value)
        snapshot = {
            "input_cargo_ids": input_cargo_ids,
            "vehicle_id": vehicle_id,
        }
    except Exception:
        return None, "audit_capture_failed"
    if len(input_cargo_ids) != len(set(input_cargo_ids)):
        return snapshot, "invalid_cargo_trajectory"
    return snapshot, ""


def _call_identity(snapshot: dict | None, solve_index: int) -> dict:
    if not isinstance(snapshot, dict):
        return {
            "solve_index": solve_index,
            "vehicle_id": None,
            "input_cargo_ids": [],
        }
    return {
        "solve_index": solve_index,
        "vehicle_id": snapshot.get("vehicle_id"),
        "input_cargo_ids": list(snapshot.get("input_cargo_ids") or []),
    }


def _capture_successful_call(
    audit: dict,
    snapshot: dict | None,
    snapshot_error: str,
    result: object,
    solve_index: int,
) -> None:
    if snapshot_error:
        _mark_audit_invalid(audit, snapshot_error)
    call = {
        **_call_identity(snapshot, solve_index),
        "placed_cargo_ids": [],
        "unplaced_cargo_ids": [],
        "r006_blocked_cargo_ids": [],
        "unplaced_reasons": [],
        "solver_status": "invalid",
    }
    try:
        if not isinstance(result, dict):
            raise TypeError("solver result is not a dict")
        solver_status = result.get("status")
        placed_rows = result.get("result")
        unplaced_rows = result.get("unplaced")
        if not isinstance(solver_status, str):
            raise TypeError("solver status is not a string")
        if not isinstance(placed_rows, list) or not isinstance(unplaced_rows, list):
            raise TypeError("solver cargo collections are not lists")
        if not all(isinstance(row, dict) for row in placed_rows + unplaced_rows):
            raise TypeError("solver cargo row is not a dict")

        placed_ids = [_audit_identifier(row.get("cargo_id")) for row in placed_rows]
        unplaced_ids = [_audit_identifier(row.get("cargo_id")) for row in unplaced_rows]
        unplaced_reasons = [
            {
                "cargo_id": cargo_id,
                "reason": ""
                if row.get("unplaced_reason") is None
                else str(row.get("unplaced_reason", "")),
            }
            for cargo_id, row in zip(unplaced_ids, unplaced_rows)
        ]
        r006_ids = [
            row["cargo_id"] for row in unplaced_reasons if row["reason"] == "r006_unload_block"
        ]
        call.update(
            {
                "placed_cargo_ids": placed_ids,
                "unplaced_cargo_ids": unplaced_ids,
                "r006_blocked_cargo_ids": r006_ids,
                "unplaced_reasons": unplaced_reasons,
                "solver_status": solver_status,
            }
        )
    except Exception:
        audit.setdefault("solver_calls", []).append(call)
        _mark_audit_invalid(audit, "invalid_solver_result")
        return

    audit.setdefault("solver_calls", []).append(call)
    input_ids = call["input_cargo_ids"]
    placed_ids = call["placed_cargo_ids"]
    unplaced_ids = call["unplaced_cargo_ids"]
    reason_ids = [row["cargo_id"] for row in call["unplaced_reasons"]]
    invalid_trajectory = (
        len(input_ids) != len(set(input_ids))
        or len(placed_ids) != len(set(placed_ids))
        or len(unplaced_ids) != len(set(unplaced_ids))
        or bool(set(placed_ids) & set(unplaced_ids))
        or set(input_ids) != set(placed_ids) | set(unplaced_ids)
        or not set(call["r006_blocked_cargo_ids"]) <= set(unplaced_ids)
        or not set(reason_ids) <= set(unplaced_ids)
    )
    if invalid_trajectory:
        _mark_audit_invalid(audit, "invalid_cargo_trajectory")


def _capture_failed_call(
    audit: dict,
    snapshot: dict | None,
    snapshot_error: str,
    exc: BaseException,
    solve_index: int,
) -> None:
    if snapshot_error:
        _mark_audit_invalid(audit, snapshot_error)
    audit.setdefault("solver_calls", []).append(
        {
            **_call_identity(snapshot, solve_index),
            "solver_status": "exception",
            "error_type": type(exc).__name__,
        }
    )
    _mark_audit_invalid(audit, "solver_execution_failed")


def _finalize_worker_audit(audit: dict, *, capture_completed: bool) -> dict:
    audit["capture_completed"] = bool(capture_completed)
    if not capture_completed:
        _mark_audit_invalid(audit, "audit_capture_failed")
    if not audit.get("audit_evidence_valid"):
        return audit

    calls = audit.get("solver_calls")
    if not isinstance(calls, list) or not calls:
        _mark_audit_invalid(audit, "blockspace_solver_not_invoked")
        return audit

    solve_indices = [call.get("solve_index") for call in calls if isinstance(call, dict)]
    if (
        len(solve_indices) != len(calls)
        or any(not isinstance(index, int) or index < 1 for index in solve_indices)
        or solve_indices != sorted(solve_indices)
        or len(solve_indices) != len(set(solve_indices))
    ):
        _mark_audit_invalid(audit, "relay_trajectory_ambiguous")
        return audit

    events = []
    try:
        for call in calls:
            solve_index = call["solve_index"]
            vehicle_id = _audit_identifier(call["vehicle_id"])
            r006_ids = list(call["r006_blocked_cargo_ids"])
            if len(r006_ids) != len(set(r006_ids)):
                raise ValueError("duplicate R006 event")
            events.extend(
                (solve_index, _audit_identifier(cargo_id), vehicle_id) for cargo_id in r006_ids
            )
    except Exception:
        _mark_audit_invalid(audit, "invalid_cargo_trajectory")
        return audit

    relay_events = []
    for event in events:
        rejected_index, cargo_id, rejected_vehicle = event
        later_placements = [
            call
            for call in calls
            if call["solve_index"] > rejected_index
            and cargo_id in call.get("placed_cargo_ids", [])
            and str(call.get("vehicle_id")) != rejected_vehicle
        ]
        if len(later_placements) > 1:
            _mark_audit_invalid(audit, "relay_trajectory_ambiguous")
            return audit
        if later_placements:
            relay_events.append(event)

    audit["r006_unload_block_event_count"] = len(events)
    audit["r006_unload_block_cargo_count"] = len({event[1] for event in events})
    audit["r006_unload_block_vehicle_count"] = len({event[2] for event in events})
    audit["r006_relay_success_event_count"] = len(relay_events)
    audit["r006_relay_success_cargo_count"] = len({event[1] for event in relay_events})
    return audit


@contextmanager
def capture_blockspace_r006_audit(enabled: bool = False):
    if not enabled:
        yield None
        return

    global _R006_AUDIT_PATCH_ACTIVE
    if _R006_AUDIT_PATCH_ACTIVE:
        raise RuntimeError("r006_audit_patch_already_active")

    from src.loadagent.domain.packing.block_space_packing import BlockSpaceSolver

    audit = _new_worker_audit()
    original_solve = inspect.getattr_static(BlockSpaceSolver, "solve")
    solve_was_owned = "solve" in BlockSpaceSolver.__dict__
    solve_index = 0

    def audited_solve(self, *args, **kwargs):
        nonlocal solve_index
        solve_index += 1
        snapshot, snapshot_error = _best_effort_snapshot_inputs(args, kwargs)
        try:
            result = original_solve(self, *args, **kwargs)
        except BaseException as exc:
            try:
                _capture_failed_call(
                    audit,
                    snapshot,
                    snapshot_error,
                    exc,
                    solve_index,
                )
            except BaseException:
                _mark_audit_invalid(audit, "audit_capture_failed")
            raise
        try:
            _capture_successful_call(
                audit,
                snapshot,
                snapshot_error,
                result,
                solve_index,
            )
        except BaseException:
            _mark_audit_invalid(audit, "audit_capture_failed")
        return result

    _R006_AUDIT_PATCH_ACTIVE = True
    patch_installed = False
    try:
        setattr(BlockSpaceSolver, "solve", audited_solve)
        patch_installed = True
        yield audit
    finally:
        try:
            if patch_installed:
                if solve_was_owned:
                    setattr(BlockSpaceSolver, "solve", original_solve)
                else:
                    delattr(BlockSpaceSolver, "solve")
        finally:
            _R006_AUDIT_PATCH_ACTIVE = False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cargo", required=True)
    parser.add_argument("--vehicles", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--capture-r006-relay-audit", action="store_true")
    args = parser.parse_args(argv)
    output_path = Path(args.output)
    audit = None
    try:
        config = json.loads(Path(args.config).read_text(encoding="utf-8"))
        with capture_safe_planner_checkpoint(output_path):
            if args.capture_r006_relay_audit:
                with capture_blockspace_r006_audit(enabled=True) as audit:
                    result = run_planning(args.cargo, args.vehicles, config=config)
            else:
                result = run_planning(args.cargo, args.vehicles, config=config)
        payload = {"ok": True, "result": result}
        if args.capture_r006_relay_audit:
            payload["worker_audit"] = _finalize_worker_audit(
                audit,
                capture_completed=True,
            )
        exit_code = 0
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:
        payload = {"ok": False, "error_type": type(exc).__name__}
        if args.capture_r006_relay_audit:
            if audit is None:
                audit = _new_worker_audit()
            payload["worker_audit"] = _finalize_worker_audit(
                audit,
                capture_completed=False,
            )
        exit_code = 1
    with output_path.open("wb") as stream:
        pickle.dump(payload, stream, protocol=pickle.HIGHEST_PROTOCOL)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
