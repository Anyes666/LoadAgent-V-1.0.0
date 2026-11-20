"""Checkpointing wrapper for the full-auto simulation runtime."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any, Iterable

from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.warehouse_events import WarehouseEvent

from .full_auto_runtime import FullAutoSimulationRuntime
from .simulation_reporting import build_simulation_report


class ArchivedFullAutoSimulationRuntime:
    """Persist each completed exogenous-event boundary as immutable facts."""

    def __init__(
        self,
        events: Iterable[WarehouseEvent],
        *,
        archive: Any,
        simulation_run_id: str,
        automatic_dispatch: bool = False,
        state_snapshot_every: int = 500,
        current_candidate_limit: int = 1,
    ) -> None:
        self._events = tuple(events)
        self._events_by_id = {event.event_id: event for event in self._events}
        self._archive = archive
        self._simulation_run_id = str(simulation_run_id).strip()
        self._automatic_dispatch = bool(automatic_dispatch)
        self._state_snapshot_every = int(state_snapshot_every)
        if self._state_snapshot_every <= 0:
            raise ValueError("state_snapshot_every_positive_required")
        self._runtime = FullAutoSimulationRuntime(
            self._events,
            automatic_dispatch=self._automatic_dispatch,
            current_candidate_limit=current_candidate_limit,
        )
        self._persisted_decisions = 0
        self._persisted_issues = 0
        self._persisted_dispatches = 0
        self._persisted_operation_actions = 0
        self._persisted_event_count = 0
        self._fatal_error: dict[str, Any] | None = None
        self._restore_metadata = {
            "mode": "NEW_RUN",
            "state_snapshot_event_count": 0,
            "tail_event_count": 0,
        }
        self._append_status("RUNNING")

    @classmethod
    def restore(
        cls,
        events: Iterable[WarehouseEvent],
        *,
        archive: Any,
        simulation_run_id: str,
        automatic_dispatch: bool = False,
        state_snapshot_every: int = 500,
        current_candidate_limit: int = 1,
    ) -> "ArchivedFullAutoSimulationRuntime":
        loaded = archive.load_run(simulation_run_id)
        checkpoint = loaded["latest_checkpoint"]
        if checkpoint is None:
            raise RuntimeError("simulation_checkpoint_not_found")
        expected = checkpoint["payload"]
        event_tuple = tuple(events)
        state_snapshot = archive.load_latest_state_snapshot(simulation_run_id)
        checkpoint_count = int(expected["processed_event_count"])
        snapshot_count = (
            0 if state_snapshot is None else int(state_snapshot["processed_event_count"])
        )
        if snapshot_count > checkpoint_count:
            raise RuntimeError("simulation_state_snapshot_ahead_of_checkpoint")
        runtime = (
            FullAutoSimulationRuntime(
                event_tuple,
                automatic_dispatch=automatic_dispatch,
                current_candidate_limit=current_candidate_limit,
            )
            if state_snapshot is None
            else FullAutoSimulationRuntime.from_state(
                event_tuple,
                state_snapshot["state"],
            )
        )
        if runtime.snapshot()["current_candidate_limit"] != current_candidate_limit:
            raise RuntimeError("simulation_checkpoint_candidate_policy_mismatch")
        for _ in range(checkpoint_count - snapshot_count):
            state = runtime.advance_to_next_event()
            if state["status"] == "INTEGRITY_FATAL":
                raise RuntimeError("simulation_checkpoint_replay_failed")
        state = runtime.snapshot()
        if state["state_sha256"] != expected["state_sha256"]:
            raise RuntimeError("simulation_checkpoint_state_hash_mismatch")

        instance = cls.__new__(cls)
        instance._events = event_tuple
        instance._events_by_id = {event.event_id: event for event in instance._events}
        instance._archive = archive
        instance._simulation_run_id = str(simulation_run_id).strip()
        instance._automatic_dispatch = bool(automatic_dispatch)
        instance._state_snapshot_every = int(state_snapshot_every)
        if instance._state_snapshot_every <= 0:
            raise ValueError("state_snapshot_every_positive_required")
        instance._runtime = runtime
        instance._persisted_decisions = len(state["decisions"])
        instance._persisted_issues = len(state["issues"])
        instance._persisted_dispatches = len(state["dispatches"])
        instance._persisted_operation_actions = sum(
            fact["fact_type"] == "OPERATION_ACTION" for fact in loaded["facts"]
        )
        instance._persisted_event_count = int(expected["processed_event_count"])
        instance._fatal_error = None
        instance._restore_metadata = {
            "mode": (
                "EVENT_REPLAY_FROM_START"
                if state_snapshot is None
                else "STATE_SNAPSHOT_TAIL_REPLAY"
            ),
            "state_snapshot_event_count": snapshot_count,
            "tail_event_count": checkpoint_count - snapshot_count,
        }
        return instance

    def restore_metadata(self) -> dict[str, Any]:
        return deepcopy(self._restore_metadata)

    def snapshot(self) -> dict[str, Any]:
        state = self._runtime.snapshot()
        if self._fatal_error is None:
            return state
        body = {
            **{key: deepcopy(value) for key, value in state.items() if key != "state_sha256"},
            "status": "INTEGRITY_FATAL",
            "fatal_error": deepcopy(self._fatal_error),
            "issues": [
                *deepcopy(state["issues"]),
                {
                    "issue_id": f"ISSUE-FATAL-{self._fatal_error['failure_evidence_sha256'][:16]}",
                    "classification": "INTEGRITY_FATAL",
                    "status": "TERMINATED",
                    **deepcopy(self._fatal_error),
                },
            ],
        }
        return {**body, "state_sha256": canonical_sha256(body)}

    def next_event_summary(self) -> dict[str, Any] | None:
        return self._runtime.next_event_summary()

    def advance_to_next_event(self) -> dict[str, Any]:
        self.advance_event_boundary()
        return self.snapshot()

    def advance_event_boundary(self) -> dict[str, Any]:
        if self._fatal_error is not None:
            state = self.snapshot()
            return self._delta_from_state(state)
        delta = self._runtime.advance_event_boundary()
        if delta["status"] == "INTEGRITY_FATAL":
            self._append_status("TERMINATED_INTEGRITY")
            return delta
        if delta["processed_event_count"] == self._persisted_event_count:
            return delta
        try:
            self._persist_event_boundary(delta)
        except Exception as exc:
            self._terminate_for_archive_failure(exc)
            return self._delta_from_state(self.snapshot())
        if delta["status"] == "COMPLETED":
            self._append_status("COMPLETED")
        return delta

    def run_until_end(self) -> dict[str, Any]:
        status = self.snapshot()["status"]
        while status not in {"COMPLETED", "INTEGRITY_FATAL"}:
            status = self.advance_event_boundary()["status"]
        return self.snapshot()

    @staticmethod
    def _delta_from_state(state: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": state["status"],
            "current_virtual_time": state["current_virtual_time"],
            "last_processed_event_id": state["last_processed_event_id"],
            "processed_event_count": state["processed_event_count"],
            "state_sha256": state["state_sha256"],
            "decisions": [],
            "issues": deepcopy(state["issues"][-1:]),
            "dispatches": [],
            "operation_sources": [],
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }

    def _persist_event_boundary(self, delta: dict[str, Any]) -> None:
        event_id = str(delta["last_processed_event_id"])
        event = self._events_by_id[event_id]
        facts = [
            {
                "fact_type": "EXOGENOUS_EVENT",
                "fact_id": event.event_id,
                "occurred_at": event.simulated_at,
                "payload": event.to_dict(),
                "idempotency_key": f"event:{event.event_id}",
            }
        ]
        operation_facts = self._operation_action_facts(delta["operation_sources"])
        facts.extend(operation_facts)
        for index, decision in enumerate(
            delta["decisions"],
            self._persisted_decisions + 1,
        ):
            decision_id = f"DECISION-{index:08d}"
            occurred_at = datetime.fromisoformat(decision["decision_at"])
            facts.extend(
                (
                    {
                        "fact_type": "DECISION",
                        "fact_id": decision_id,
                        "occurred_at": occurred_at,
                        "payload": decision,
                        "idempotency_key": f"decision:{index}",
                    },
                    {
                        "fact_type": "ECONOMICS",
                        "fact_id": f"ECONOMICS-{index:08d}",
                        "occurred_at": occurred_at,
                        "payload": self._economics_fact(decision_id, decision),
                        "idempotency_key": f"economics:{index}",
                    },
                )
            )
        for issue in delta["issues"]:
            occurred = issue.get("next_decision_at") or event.simulated_at.isoformat()
            facts.append(
                {
                    "fact_type": "ISSUE",
                    "fact_id": issue["issue_id"],
                    "occurred_at": datetime.fromisoformat(occurred),
                    "payload": issue,
                    "idempotency_key": f"issue:{issue['issue_id']}",
                }
            )
        for dispatch in delta["dispatches"]:
            facts.append(
                {
                    "fact_type": "DISPATCH",
                    "fact_id": dispatch["dispatch_id"],
                    "occurred_at": datetime.fromisoformat(dispatch["dispatched_at"]),
                    "payload": dispatch,
                    "idempotency_key": f"dispatch:{dispatch['dispatch_id']}",
                }
            )
        checkpoint_number = int(delta["processed_event_count"])
        facts.append(
            {
                "fact_type": "CHECKPOINT",
                "fact_id": f"CHECKPOINT-{checkpoint_number:08d}",
                "occurred_at": datetime.fromisoformat(delta["current_virtual_time"]),
                "payload": {
                    "processed_event_count": checkpoint_number,
                    "last_processed_event_id": delta["last_processed_event_id"],
                    "state_sha256": delta["state_sha256"],
                    "execution_scope": "SIMULATION",
                    "external_writeback_count": 0,
                },
                "idempotency_key": f"checkpoint:{checkpoint_number}",
            }
        )
        if delta["status"] == "COMPLETED":
            facts.extend(self._completed_report_facts(self._runtime.snapshot()))
        persist_state = (
            checkpoint_number == 1
            or checkpoint_number % self._state_snapshot_every == 0
            or delta["status"] == "COMPLETED"
        )
        self._archive.append_event_boundary(
            simulation_run_id=self._simulation_run_id,
            facts=facts,
            state_snapshot=(self._runtime.export_state() if persist_state else None),
        )
        self._persisted_decisions += len(delta["decisions"])
        self._persisted_issues += len(delta["issues"])
        self._persisted_dispatches += len(delta["dispatches"])
        self._persisted_operation_actions += len(operation_facts)
        self._persisted_event_count = checkpoint_number

    def _operation_action_facts(
        self,
        sources: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        facts = []

        def append_action(
            source: dict[str, Any],
            *,
            action_type: str,
            from_state: str,
            to_state: str,
            payload: dict[str, Any],
            causation_id: str | None = None,
        ) -> str:
            event = dict(source["event"])
            sequence = self._persisted_operation_actions + len(facts) + 1
            action_id = f"ACTION-{sequence:08d}"
            action = {
                "contract_version": "loadagent-operation-action-v1",
                "action_id": action_id,
                "action_sequence": sequence,
                "simulation_run_id": self._simulation_run_id,
                "scenario_id": source.get("scenario_id") or event.get("scenario_id"),
                "simulated_at": source.get("simulated_at")
                or event.get("simulated_at")
                or event["occurred_at"],
                "action_type": action_type,
                "causation_id": causation_id
                or source.get("causation_id")
                or event.get("causation_id"),
                "correlation_id": source.get("correlation_id") or event.get("correlation_id"),
                "source_fact_id": event["event_id"],
                "source_event_sha256": event["event_sha256"],
                "lane_id": source.get("lane_id") or event["payload"]["lane_id"],
                "bay_id": source.get("bay_id") or event["payload"].get("bay_id"),
                "task_id": source.get("task_id"),
                "vehicle_instance_id": source.get("vehicle_instance_id")
                or event.get("entity_id")
                or event.get("vehicle_id"),
                "cargo_id": source.get("cargo_id"),
                "from_state": from_state,
                "to_state": to_state,
                "payload": payload,
                "execution_scope": "SIMULATION",
                "external_writeback_count": 0,
            }
            required = (
                "scenario_id",
                "simulated_at",
                "action_type",
                "causation_id",
                "correlation_id",
                "source_fact_id",
                "source_event_sha256",
                "lane_id",
                "bay_id",
                "vehicle_instance_id",
                "from_state",
                "to_state",
            )
            if any(not str(action[field] or "").strip() for field in required):
                raise ValueError("operation_action_identity_incomplete")
            if len(str(action["source_event_sha256"])) != 64:
                raise ValueError("operation_action_source_sha256_invalid")
            facts.append(
                {
                    "fact_type": "OPERATION_ACTION",
                    "fact_id": action_id,
                    "occurred_at": datetime.fromisoformat(action["simulated_at"]),
                    "payload": action,
                    "idempotency_key": f"operation-action:{action_id}",
                }
            )
            return action_id

        for source in sources:
            event = dict(source["event"])
            source_kind = source.get("source_kind")
            if source_kind == "YARD_EVENT":
                event_type = str(event["event_type"])
                yard_payload = dict(event["payload"])
                if event_type in {"VEHICLE_BAY_ASSIGNED", "VEHICLE_QUEUED"}:
                    append_action(
                        source,
                        action_type=event_type,
                        from_state="AVAILABLE",
                        to_state=("AT_BAY" if event_type == "VEHICLE_BAY_ASSIGNED" else "QUEUED"),
                        payload={
                            "vehicle_type": yard_payload["vehicle_type"],
                            "queue_position": yard_payload["queue_position"],
                        },
                    )
                elif event_type == "VEHICLE_BAY_RELEASED":
                    dispatched_action_id = append_action(
                        source,
                        action_type="VEHICLE_DISPATCHED",
                        from_state="AT_BAY",
                        to_state="DISPATCHED",
                        payload={},
                    )
                    append_action(
                        source,
                        action_type="BAY_RELEASED",
                        from_state="OCCUPIED",
                        to_state="AVAILABLE",
                        payload={},
                        causation_id=dispatched_action_id,
                    )
                elif event_type == "VEHICLE_ADVANCED":
                    append_action(
                        source,
                        action_type="VEHICLE_BAY_ASSIGNED",
                        from_state="QUEUED",
                        to_state="AT_BAY",
                        payload={
                            "previous_vehicle_id": yard_payload["previous_vehicle_id"],
                            "queue_position": 0,
                        },
                    )
                else:
                    raise ValueError("operation_action_yard_event_unsupported")
                continue
            if source_kind != "LOAD_EVENT":
                raise ValueError("operation_action_source_kind_invalid")
            event_type = str(event["event_type"])
            event_payload = dict(event["payload"])
            if event_type == "START_LOADING":
                append_action(
                    source,
                    action_type="START_LOADING",
                    from_state=source["from_state"],
                    to_state=source["to_state"],
                    payload={"actor": event_payload.get("actor")},
                )
            elif event_type == "LOAD_CARGO":
                placement = source.get("placement")
                if not isinstance(placement, dict):
                    raise ValueError("operation_action_load_placement_missing")
                coordinates = dict(placement.get("placement") or {})
                exact = coordinates.get("resolution") == "EXACT"
                append_action(
                    source,
                    action_type="LOAD_CARGO",
                    from_state=source["from_state"],
                    to_state=source["to_state"],
                    payload={
                        "load_seq": int(placement.get("load_seq") or 0),
                        "x_cm": coordinates.get("x_cm"),
                        "y_cm": coordinates.get("y_cm"),
                        "z_cm": coordinates.get("z_cm"),
                        "dim_x_cm": placement.get("dim_x_cm"),
                        "dim_y_cm": placement.get("dim_y_cm"),
                        "dim_z_cm": placement.get("dim_z_cm"),
                        "orientation": coordinates.get("orientation"),
                        "handling_method": event_payload.get("handling_method"),
                        "locked": bool(event_payload.get("locked")),
                        "render_status": ("RENDERABLE" if exact else "ACTION_NOT_RENDERABLE"),
                    },
                )
            elif event_type == "LOCK_CARGO":
                append_action(
                    source,
                    action_type="LOCK_CARGO",
                    from_state=source["from_state"],
                    to_state=source["to_state"],
                    payload={"locked": True},
                )
            elif event_type == "SEAL":
                post_check_action_id = append_action(
                    source,
                    action_type="POST_CHECK_COMPLETED",
                    from_state="PARTIALLY_LOCKED",
                    to_state="PARTIALLY_LOCKED",
                    payload={
                        "status": "PASS",
                        "review": source.get("review"),
                        "post_check": source.get("post_check"),
                        "decision_package_sha256": source.get("decision_package_sha256"),
                    },
                )
                append_action(
                    source,
                    action_type="SEAL",
                    from_state=source["from_state"],
                    to_state=source["to_state"],
                    payload={"review": event_payload.get("review")},
                    causation_id=post_check_action_id,
                )
            elif event_type == "DISPATCH":
                append_action(
                    source,
                    action_type="DISPATCH",
                    from_state=source["from_state"],
                    to_state=source["to_state"],
                    payload={
                        "actor": event_payload.get("actor"),
                        "execution_scope": event_payload.get("execution_scope"),
                    },
                )
            else:
                raise ValueError("operation_action_load_event_unsupported")
        return facts

    @staticmethod
    def _economics_fact(
        decision_id: str,
        decision: dict[str, Any],
    ) -> dict[str, Any]:
        completeness = decision.get("cost_completeness")
        profit_fields = (
            "contribution_profit_p10_yuan",
            "contribution_profit_p50_yuan",
            "contribution_profit_p90_yuan",
        )
        profits = {field: decision.get(field) for field in profit_fields}
        if completeness == "COMPLETE" and all(value is not None for value in profits.values()):
            economic_status = "DETERMINATE"
        elif completeness is not None or decision.get("reason_code") == ("PROFIT_NOT_DETERMINABLE"):
            economic_status = "PROFIT_NOT_DETERMINABLE"
        else:
            economic_status = "NOT_EVALUATED"
        return {
            "decision_id": decision_id,
            "decision_sha256": canonical_sha256(decision),
            "economic_status": economic_status,
            "recommended_action": decision.get("recommended_action"),
            "cost_completeness": completeness,
            **profits,
            "economic_evidence_label": decision.get("economic_evidence_label"),
            "alternative_sha256": decision.get("alternative_sha256"),
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }

    def _completed_report_facts(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        report = build_simulation_report(
            snapshot=state,
            events=self._events,
            simulation_run_id=self._simulation_run_id,
        )
        occurred_at = datetime.fromisoformat(state["current_virtual_time"])
        facts = []
        for daily in report["daily_metrics"]:
            date = daily["date"]
            facts.append(
                {
                    "fact_type": "DAILY_METRICS",
                    "fact_id": f"DAILY-METRICS-{date}",
                    "occurred_at": occurred_at,
                    "payload": {
                        **daily,
                        "execution_scope": "SIMULATION",
                        "external_writeback_count": 0,
                    },
                    "idempotency_key": f"daily-metrics:{date}",
                }
            )
        facts.append(
            {
                "fact_type": "FINAL_SUMMARY",
                "fact_id": "FINAL-SUMMARY",
                "occurred_at": occurred_at,
                "payload": report,
                "idempotency_key": "final-summary",
            }
        )
        return facts

    def _append_status(self, status: str) -> None:
        self._archive.append_fact(
            simulation_run_id=self._simulation_run_id,
            fact_type="RUN_STATUS",
            fact_id=f"STATUS-{status}",
            occurred_at=(
                datetime.fromisoformat(self._runtime.snapshot()["current_virtual_time"])
                if self._runtime.snapshot()["current_virtual_time"]
                else self._events[0].simulated_at
            ),
            payload={
                "status": status,
                "execution_scope": "SIMULATION",
                "external_writeback_count": 0,
                "production_release_allowed": False,
            },
            idempotency_key=f"status:{status}",
        )

    def _terminate_for_archive_failure(self, exc: Exception) -> None:
        error_code = f"simulation_archive_write_failed:{str(exc).strip() or type(exc).__name__}"
        body = {
            "error_code": error_code,
            "error_type": type(exc).__name__,
            "processed_event_count": self._runtime.snapshot()["processed_event_count"],
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }
        self._fatal_error = {
            **body,
            "failure_evidence_sha256": canonical_sha256(body),
        }


__all__ = ["ArchivedFullAutoSimulationRuntime"]
