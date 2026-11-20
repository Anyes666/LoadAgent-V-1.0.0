"""Approval and loading-state coordination for warehouse simulation."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Mapping

from src.loadagent.application.simulation.decision_snapshot_adapter import (
    capture_simulation_decision_snapshot,
)
from src.loadagent.application.simulation.decision_package_adapter import (
    DecisionPackageBindingError,
    build_task_decision_package,
    decision_package_matches_task,
)
from src.loadagent.domain.decision_snapshot import (
    DecisionActionType,
    DecisionSnapshotLedger,
    create_decision_action,
    create_decision_outcome,
)
from src.loadagent.domain.dispatch_advice import (
    DispatchAdvice,
    DispatchAdviceStatus,
    FeasibilityScope,
)
from src.loadagent.domain.loading_state import (
    LoadEventType,
    Placement,
    VehicleLoadSnapshot,
    VehicleLoadState,
    append_load_event,
    replay_load_events,
)
from src.loadagent.domain.operational_contracts import MoneyAmount, canonical_sha256
from src.loadagent.domain.runtime_guardrails import RollingDispatchRuntimeConfig
from src.loadagent.domain.rules.rule_confirm import RULES_REGISTRY
from src.loadagent.domain.safe_candidates import ECONOMIC_FIELDS, select_safe_top3

from .planning_adapter import (
    CandidateProposal,
    ProposalSet,
    SimulationPlanningAdapter,
    simulation_state_sha256,
)
from .manual_adjustment import validate_manual_adjustment
from .state_codec import (
    AUTOMATIC_ECONOMIC_OVERRIDE_ACTOR,
    SIMULATION_STATE_VERSION,
    export_session_state,
    load_event_from_dict,
    normalize_automatic_audit_context,
    restore_session_state,
    signed_state,
    verified_state_body,
)


_AUTOMATIC_RULE_IDS = frozenset(str(row["rule_id"]) for row in RULES_REGISTRY)


def validate_automatic_economic_override_rule_evidence(candidate) -> None:
    checks = candidate.post_check or ()
    if len(checks) != len(_AUTOMATIC_RULE_IDS):
        raise ValueError("simulation_automatic_rule_evidence_invalid")
    checks_by_rule = {}
    for check in checks:
        if not isinstance(check, Mapping):
            raise ValueError("simulation_automatic_rule_evidence_invalid")
        rule_id = check.get("rule_id")
        status = check.get("status")
        if rule_id not in _AUTOMATIC_RULE_IDS or rule_id in checks_by_rule:
            raise ValueError("simulation_automatic_rule_evidence_invalid")
        checks_by_rule[rule_id] = status
    if set(checks_by_rule) != _AUTOMATIC_RULE_IDS:
        raise ValueError("simulation_automatic_rule_evidence_invalid")
    if any(
        status != "pass" and not (rule_id == "R011" and status == "report_only")
        for rule_id, status in checks_by_rule.items()
    ):
        raise ValueError("simulation_automatic_rule_evidence_invalid")


class SimulationCoordinator:
    """Own approval gates while leaving coordinates to the existing planner."""

    def __init__(
        self,
        session,
        *,
        planning_adapter=None,
        review_volume_ratio: float = 0.90,
        repository=None,
        scenario_id: str | None = None,
        rolling_dispatch_config: (Mapping[str, Any] | RollingDispatchRuntimeConfig | None) = None,
        rolling_dispatch_advisor=None,
        decision_snapshot_builder=None,
        dispatch_advice_now_provider=None,
        simulation_datetime_provider=None,
    ):
        self.session = session
        self.planning_adapter = planning_adapter or SimulationPlanningAdapter()
        self.review_volume_ratio = float(review_volume_ratio)
        self.scenario_version = 0
        self._proposals: dict[str, ProposalSet] = {}
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load_snapshot_cache: dict[tuple[str, str], VehicleLoadSnapshot] = {}
        self._idempotency: dict[str, tuple[str, dict[str, Any]]] = {}
        if simulation_datetime_provider is not None and not callable(simulation_datetime_provider):
            raise ValueError("simulation_datetime_provider_invalid")
        self._simulation_datetime_provider = simulation_datetime_provider
        self._last_event_at = self._simulation_datetime()
        self.repository = repository
        self.scenario_id = str(scenario_id or "").strip() or None
        self._storage_revision = 0
        self._command_before_state: dict[str, Any] | None = None
        self._rolling_dispatch_config = (
            rolling_dispatch_config
            if isinstance(rolling_dispatch_config, RollingDispatchRuntimeConfig)
            else RollingDispatchRuntimeConfig.from_mapping(rolling_dispatch_config)
        )
        self.rolling_dispatch_advisor = rolling_dispatch_advisor
        self._decision_snapshot_builder = decision_snapshot_builder
        if dispatch_advice_now_provider is not None and not callable(dispatch_advice_now_provider):
            raise ValueError("dispatch_advice_now_provider_invalid")
        self._dispatch_advice_now_provider = dispatch_advice_now_provider
        if self._rolling_dispatch_config.enabled and self.rolling_dispatch_advisor is None:
            raise ValueError("rolling_dispatch_advisor_required")
        if self.rolling_dispatch_advisor is not None and not hasattr(
            self.rolling_dispatch_advisor, "advise"
        ):
            raise ValueError("rolling_dispatch_advisor_invalid")
        if self._decision_snapshot_builder is not None and not callable(
            self._decision_snapshot_builder
        ):
            raise ValueError("decision_snapshot_builder_invalid")
        self._dispatch_advices: dict[str, DispatchAdvice] = {}
        self._validated_dispatch_proposals: dict[str, ProposalSet] = {}
        self._decision_ledger = DecisionSnapshotLedger()
        self._current_advice_sha256: str | None = None
        self._released_reserved_cargo_ids: set[str] = set()
        if self.repository is not None:
            if self.scenario_id is None:
                raise ValueError("simulation_scenario_id_required")
            created = self.repository.create_simulation_scenario(
                self.scenario_id,
                state=self.export_state(),
                actor="system",
            )
            self._storage_revision = int(created["revision"])

    @classmethod
    def restore(
        cls,
        repository,
        scenario_id: str,
        *,
        planning_adapter=None,
        rolling_dispatch_advisor=None,
        decision_snapshot_builder=None,
        rolling_dispatch_config=None,
        dispatch_advice_now_provider=None,
        simulation_datetime_provider=None,
    ):
        current, replayed = repository.get_simulation_restore_snapshot(scenario_id)
        if current["state"] != replayed["state"]:
            raise RuntimeError("simulation_projection_replay_mismatch")
        body = verified_state_body(current["state"])
        session = restore_session_state(body["session"])
        stored_config = body.get("rolling_dispatch_config")
        coordinator = cls(
            session,
            planning_adapter=planning_adapter,
            rolling_dispatch_config=(
                rolling_dispatch_config if rolling_dispatch_config is not None else stored_config
            ),
            rolling_dispatch_advisor=rolling_dispatch_advisor,
            decision_snapshot_builder=decision_snapshot_builder,
            dispatch_advice_now_provider=dispatch_advice_now_provider,
            simulation_datetime_provider=simulation_datetime_provider,
        )
        coordinator.repository = repository
        coordinator.scenario_id = str(scenario_id).strip()
        coordinator._storage_revision = int(current["revision"])
        coordinator._import_state(current["state"])
        return coordinator

    def _task_to_state(self, task: Mapping[str, Any]) -> dict[str, Any]:
        value = {
            "task_id": task["task_id"],
            "proposal_set_id": task["proposal_set_id"],
            "candidate": task["candidate"].to_dict(),
            "status": task["status"],
            "actor": task["actor"],
            "loaded_cargo_ids": sorted(task["loaded_cargo_ids"]),
            "manual_placements": deepcopy(task.get("manual_placements") or []),
            "manual_adjustments": deepcopy(task.get("manual_adjustments") or []),
            "manual_loaded_quantities": deepcopy(task.get("manual_loaded_quantities") or {}),
            "review": deepcopy(task["review"]),
            "approval": deepcopy(task["approval"]),
            "decision_package": deepcopy(task.get("decision_package")),
            "decision_package_sha256": task.get("decision_package_sha256"),
            "decision_package_status": str(task.get("decision_package_status") or "NOT_BOUND"),
            "decision_package_error": task.get("decision_package_error"),
            "events": {
                vehicle_id: [event.to_dict() for event in events]
                for vehicle_id, events in sorted(task["events"].items())
            },
        }
        if task.get("audit_context") is not None:
            value["audit_context"] = deepcopy(task["audit_context"])
        if task.get("decision_id") is not None:
            value["decision_id"] = task["decision_id"]
            value["action_sha256"] = task["action_sha256"]
            if task.get("advice_sha256") is not None:
                value["advice_sha256"] = task["advice_sha256"]
        return value

    def _rolling_dispatch_config_state(self) -> dict[str, Any]:
        config = self._rolling_dispatch_config
        return {
            "enabled": config.enabled,
            "mode": config.mode,
            "heartbeat_minutes": config.heartbeat_minutes,
            "horizons_minutes": list(config.horizons_minutes),
            "writeback_enabled": config.writeback_enabled,
            "execution_scope": config.execution_scope,
            "optimization_gate": config.optimization_gate,
        }

    def export_state(self) -> dict[str, Any]:
        body = {
            "contract_version": SIMULATION_STATE_VERSION,
            "scenario_version": self.scenario_version,
            "review_volume_ratio": self.review_volume_ratio,
            "last_event_at": self._last_event_at.isoformat(),
            "session": export_session_state(self.session),
            "proposals": [proposal.to_dict() for _, proposal in sorted(self._proposals.items())],
            "tasks": [self._task_to_state(task) for _, task in sorted(self._tasks.items())],
            "idempotency": [
                {
                    "key": key,
                    "command_sha256": command_sha256,
                    "result": deepcopy(result),
                }
                for key, (command_sha256, result) in sorted(self._idempotency.items())
            ],
            "rolling_dispatch_config": self._rolling_dispatch_config_state(),
            "released_reserved_cargo_ids": sorted(self._released_reserved_cargo_ids),
            "dispatch_decision": {
                "advices": [
                    advice.to_dict() for _, advice in sorted(self._dispatch_advices.items())
                ],
                "validated_proposals": [
                    {
                        "advice_sha256": advice_sha256,
                        "proposal_set": proposal.to_dict(),
                    }
                    for advice_sha256, proposal in sorted(
                        self._validated_dispatch_proposals.items()
                    )
                ],
                "ledger": self._decision_ledger.to_dict(),
                "current_advice_sha256": self._current_advice_sha256,
            },
        }

        return signed_state(body)

    def compact_completed_history(self) -> dict[str, int]:
        """Release decision objects already projected into full-auto facts."""
        if self._command_before_state is not None:
            raise RuntimeError("simulation_compaction_during_command_forbidden")
        active_tasks = [
            task for task in self._tasks.values() if task.get("status") != "SIMULATED_DISPATCH"
        ]
        if active_tasks:
            raise RuntimeError("simulation_active_task_compaction_forbidden")
        released = {
            "task_count": len(self._tasks),
            "advice_count": len(self._dispatch_advices),
            "snapshot_count": len(self._decision_ledger.snapshots),
            "action_count": len(self._decision_ledger.actions),
            "outcome_count": len(self._decision_ledger.outcomes),
            "session_order_count": sum(
                order.get("dispatched_day") is not None
                for order in self.session.pool.orders.values()
            ),
            "session_decision_count": len(self.session.decision_log),
            "session_dispatch_count": len(self.session.dispatches),
        }
        self._released_reserved_cargo_ids = set()
        self._tasks = {}
        self._load_snapshot_cache = {}
        self._proposals = {}
        self._dispatch_advices = {}
        self._validated_dispatch_proposals = {}
        self._decision_ledger = DecisionSnapshotLedger()
        self._current_advice_sha256 = None
        self.session.pool.orders = {
            order_id: order
            for order_id, order in self.session.pool.orders.items()
            if order.get("dispatched_day") is None
        }
        self.session.decision_log = []
        self.session.dispatches = []
        return released

    def _import_state(
        self,
        value: Mapping[str, Any],
        *,
        decision_package_validation_orders_by_task: Mapping[str, Any] | None = None,
    ) -> None:
        require_exact_roundtrip = value.get("contract_version") == SIMULATION_STATE_VERSION
        body = verified_state_body(value)
        self.session = restore_session_state(body["session"])
        self.review_volume_ratio = float(body["review_volume_ratio"])
        self.scenario_version = int(body["scenario_version"])
        self._last_event_at = datetime.fromisoformat(str(body["last_event_at"]))
        self._released_reserved_cargo_ids = {
            str(value) for value in body.get("released_reserved_cargo_ids") or []
        }
        self._rolling_dispatch_config = RollingDispatchRuntimeConfig.from_mapping(
            body.get("rolling_dispatch_config")
        )
        if self._rolling_dispatch_config.enabled and self.rolling_dispatch_advisor is None:
            raise ValueError("rolling_dispatch_advisor_required")
        self._proposals = {}
        for raw in body.get("proposals") or []:
            proposal = ProposalSet.from_dict(raw)
            if proposal.proposal_set_id in self._proposals:
                raise ValueError("simulation_proposal_id_duplicate")
            self._proposals[proposal.proposal_set_id] = proposal
        if len(self._proposals) > 1:
            latest = max(
                self._proposals.values(),
                key=lambda proposal: (proposal.generated_at, proposal.proposal_set_id),
            )
            self._proposals = {latest.proposal_set_id: latest}
        self._tasks = {}
        self._load_snapshot_cache = {}
        for raw in body.get("tasks") or []:
            candidate = CandidateProposal.from_dict(raw["candidate"])
            task_id = str(raw["task_id"])
            events = {
                str(vehicle_id): [load_event_from_dict(item) for item in items]
                for vehicle_id, items in dict(raw.get("events") or {}).items()
            }
            for vehicle_id, vehicle_events in events.items():
                self._load_snapshot_cache[(task_id, vehicle_id)] = replay_load_events(
                    vehicle_events,
                    vehicle_id=vehicle_id,
                )
            if task_id in self._tasks:
                raise ValueError("simulation_task_id_duplicate")
            self._tasks[task_id] = {
                "task_id": task_id,
                "candidate": candidate,
                "proposal_set_id": str(raw["proposal_set_id"]),
                "status": str(raw["status"]),
                "actor": str(raw.get("actor") or ""),
                "events": events,
                "loaded_cargo_ids": set(raw.get("loaded_cargo_ids") or []),
                "manual_placements": deepcopy(raw.get("manual_placements") or []),
                "manual_adjustments": deepcopy(raw.get("manual_adjustments") or []),
                "manual_loaded_quantities": deepcopy(raw.get("manual_loaded_quantities") or {}),
                "review": deepcopy(raw.get("review")),
                "approval": deepcopy(raw.get("approval")),
                "decision_package": deepcopy(raw.get("decision_package")),
                "decision_package_sha256": raw.get("decision_package_sha256"),
                "decision_package_status": str(raw.get("decision_package_status") or "NOT_BOUND"),
                "decision_package_error": raw.get("decision_package_error"),
            }
            if raw.get("audit_context") is not None:
                self._tasks[task_id]["audit_context"] = deepcopy(dict(raw["audit_context"]))
            if raw.get("decision_id") is not None:
                self._tasks[task_id]["decision_id"] = str(raw["decision_id"])
                self._tasks[task_id]["action_sha256"] = str(raw["action_sha256"])
                if raw.get("advice_sha256") is not None:
                    self._tasks[task_id]["advice_sha256"] = str(raw["advice_sha256"])
            package_status = self._tasks[task_id]["decision_package_status"]
            package = self._tasks[task_id]["decision_package"]
            package_sha256 = self._tasks[task_id]["decision_package_sha256"]
            if package_status == "BOUND":
                validation_orders = self.session.pool.orders
                if decision_package_validation_orders_by_task is not None:
                    validation_orders = decision_package_validation_orders_by_task.get(task_id)
                if (
                    not isinstance(package, Mapping)
                    or not package_sha256
                    or not isinstance(validation_orders, Mapping)
                    or not decision_package_matches_task(
                        self._tasks[task_id],
                        package,
                        lane=self.session.lane,
                        orders=validation_orders,
                    )
                ):
                    raise ValueError("simulation_decision_package_binding_invalid")
            elif package is not None or package_sha256 is not None:
                raise ValueError("simulation_decision_package_unbound_payload_invalid")
        self._idempotency = {}
        for item in body.get("idempotency") or []:
            key = str(item["key"])
            if key in self._idempotency:
                raise ValueError("simulation_idempotency_key_duplicate")
            self._idempotency[key] = (
                str(item["command_sha256"]),
                deepcopy(dict(item.get("result") or {})),
            )
        dispatch = body.get("dispatch_decision")
        if not isinstance(dispatch, Mapping):
            raise ValueError("simulation_dispatch_decision_invalid")
        self._dispatch_advices = {}
        for raw in dispatch.get("advices") or ():
            advice = DispatchAdvice.from_dict(raw)
            if advice.advice_sha256 in self._dispatch_advices:
                raise ValueError("simulation_dispatch_advice_duplicate")
            self._dispatch_advices[advice.advice_sha256] = advice
        self._decision_ledger = DecisionSnapshotLedger.from_dict(dispatch.get("ledger") or {})
        snapshots_by_hash = {row.snapshot_sha256: row for row in self._decision_ledger.snapshots}
        for advice in self._dispatch_advices.values():
            if advice.source_snapshot_sha256 not in snapshots_by_hash:
                raise ValueError("simulation_advice_snapshot_reference_invalid")
        self._validated_dispatch_proposals = {}
        for item in dispatch.get("validated_proposals") or ():
            if not isinstance(item, Mapping):
                raise ValueError("simulation_validated_proposal_invalid")
            advice_sha256 = str(item.get("advice_sha256") or "")
            if advice_sha256 not in self._dispatch_advices:
                raise ValueError("simulation_proposal_advice_reference_invalid")
            if advice_sha256 in self._validated_dispatch_proposals:
                raise ValueError("simulation_validated_proposal_duplicate")
            proposal = ProposalSet.from_dict(item.get("proposal_set") or {})
            advice = self._dispatch_advices[advice_sha256]
            expected_candidate_ids = {
                alternative.candidate_id
                for alternative in advice.alternatives
                if alternative.action is DecisionActionType.DISPATCH_NOW
            }
            if {
                candidate.candidate_id for candidate in proposal.candidates
            } != expected_candidate_ids:
                raise ValueError("simulation_proposal_candidate_reference_invalid")
            for alternative in advice.alternatives:
                if alternative.action is not DecisionActionType.DISPATCH_NOW:
                    continue
                candidate = proposal.candidate(alternative.candidate_id)
                if candidate is None:
                    raise ValueError("simulation_proposal_candidate_reference_invalid")
                if candidate.order_ids != alternative.current_order_ids:
                    raise ValueError("simulation_proposal_order_reference_invalid")
                if candidate.vehicle_type_ids != alternative.vehicle_type_ids:
                    raise ValueError("simulation_proposal_vehicle_reference_invalid")
                if candidate.vehicle_instance_ids != alternative.vehicle_instance_ids:
                    raise ValueError("simulation_proposal_vehicle_instance_reference_invalid")
                placement_cargo_ids = tuple(
                    sorted(str(row.get("cargo_id") or "") for row in candidate.placements)
                )
                if (
                    placement_cargo_ids != alternative.current_cargo_ids
                    or len(placement_cargo_ids) != alternative.current_cargo_piece_count
                ):
                    raise ValueError("simulation_proposal_placement_reference_invalid")
                if not candidate.post_check or candidate.planner_result_sha256 is None:
                    raise ValueError("simulation_proposal_validation_evidence_invalid")
            self._validated_dispatch_proposals[advice_sha256] = proposal
        for advice_sha256, advice in self._dispatch_advices.items():
            if (
                any(
                    alternative.action is DecisionActionType.DISPATCH_NOW
                    for alternative in advice.alternatives
                )
                and advice_sha256 not in self._validated_dispatch_proposals
            ):
                raise ValueError("simulation_dispatch_proposal_required")
        current = dispatch.get("current_advice_sha256")
        self._current_advice_sha256 = None if current is None else str(current)
        if (
            self._current_advice_sha256 is not None
            and self._current_advice_sha256 not in self._dispatch_advices
        ):
            raise ValueError("simulation_current_advice_reference_invalid")
        actions_by_id = {row.decision_id: row for row in self._decision_ledger.actions}
        action_references = {}
        for action in actions_by_id.values():
            matching_references = [
                (advice, alternative)
                for advice in self._dispatch_advices.values()
                if advice.source_snapshot_sha256 == action.snapshot_sha256
                for alternative in advice.alternatives
                if (
                    alternative.action is action.action
                    and alternative.candidate_id == action.selected_candidate_id
                    and alternative.wait_minutes == action.wait_minutes
                )
            ]
            if not matching_references:
                raise ValueError("simulation_action_advice_reference_invalid")
            action_references[action.decision_id] = matching_references
        for task in self._tasks.values():
            decision_id = task.get("decision_id")
            if decision_id is None:
                continue
            action = actions_by_id.get(decision_id)
            if action is None or action.action_sha256 != task.get("action_sha256"):
                raise ValueError("simulation_task_action_reference_invalid")
        outcomes_by_decision = {
            outcome.decision_id: outcome for outcome in self._decision_ledger.outcomes
        }
        for action in actions_by_id.values():
            decision_tasks = [
                task
                for task in self._tasks.values()
                if task.get("decision_id") == action.decision_id
            ]
            expected_count = 1 if action.action is DecisionActionType.DISPATCH_NOW else 0
            if len(decision_tasks) != expected_count:
                raise ValueError("simulation_dispatch_action_task_count_invalid")
            if action.action is not DecisionActionType.DISPATCH_NOW:
                continue
            task = decision_tasks[0]
            semantic_match = False
            for advice, alternative in action_references[action.decision_id]:
                proposal = self._validated_dispatch_proposals.get(advice.advice_sha256)
                expected_candidate = (
                    proposal.candidate(action.selected_candidate_id) if proposal else None
                )
                if proposal is None or expected_candidate is None:
                    continue
                if (
                    task["candidate"].candidate_id == action.selected_candidate_id
                    and task["candidate"].candidate_sha256 == expected_candidate.candidate_sha256
                    and task["proposal_set_id"] == proposal.proposal_set_id
                    and task["candidate"].order_ids == alternative.current_order_ids
                    and task["candidate"].vehicle_type_ids == alternative.vehicle_type_ids
                    and task["candidate"].vehicle_instance_ids == alternative.vehicle_instance_ids
                ):
                    semantic_match = True
                    break
            if not semantic_match:
                raise ValueError("simulation_dispatch_action_task_semantics_invalid")
            outcome = outcomes_by_decision.get(action.decision_id)
            if task["status"] == "SIMULATED_DISPATCH":
                expected_order_ids, expected_vehicle_ids, expected_departure_at = (
                    self._actual_dispatch_facts(
                        task,
                        snapshots_by_hash[action.snapshot_sha256],
                    )
                )
                if (
                    outcome is None
                    or outcome.actual_result_status != "VERIFIED_EXECUTED"
                    or outcome.actual_order_ids != expected_order_ids
                    or outcome.actual_vehicle_ids != expected_vehicle_ids
                    or outcome.manual_adjustment_count != len(task["manual_adjustments"])
                    or outcome.actual_departure_at != expected_departure_at
                ):
                    raise ValueError("simulation_dispatch_outcome_task_semantics_invalid")
            elif outcome is not None:
                raise ValueError("simulation_dispatch_outcome_task_semantics_invalid")
        self._command_before_state = None
        if require_exact_roundtrip:
            exported = self.export_state()
            exported.pop("state_sha256")
            if exported != body:
                raise ValueError("simulation_state_roundtrip_mismatch")

    def _begin_command(self) -> None:
        self._command_before_state = self.export_state()

    def _rollback_unpersisted(self) -> None:
        before = self._command_before_state
        self._command_before_state = None
        if before is not None:
            self._import_state(before)

    def _persist_result(
        self,
        *,
        idempotency_key: str | None,
        command: Mapping[str, Any],
        result: Mapping[str, Any],
    ) -> None:
        before = self._command_before_state
        self._command_before_state = None
        if self.repository is None:
            return
        try:
            stored = self.repository.persist_simulation_transition(
                self.scenario_id,
                expected_revision=self._storage_revision,
                actor=str(command.get("actor") or "system"),
                action=str(command.get("action") or "UNKNOWN"),
                idempotency_key=idempotency_key,
                command=deepcopy(dict(command)),
                result=deepcopy(dict(result)),
                state=self.export_state(),
            )
        except Exception:
            if before is not None:
                self._import_state(before)
            raise
        self._storage_revision = int(stored["revision"])

    def reservations(self) -> dict[str, Any]:
        order_quantities: Counter[str] = Counter()
        vehicle_counts: Counter[str] = Counter()
        cargo_ids: set[str] = set()
        for task in self._tasks.values():
            if task["status"] == "SIMULATED_DISPATCH":
                continue
            candidate: CandidateProposal = task["candidate"]
            released = self._released_reserved_cargo_ids
            candidate_ids = {str(row.get("cargo_id") or "") for row in candidate.placements}
            released_here = candidate_ids & released
            for order_id, quantity in candidate.loaded_quantities_dict.items():
                order = self.session.pool.orders.get(order_id) or {}
                order_cargo_ids = set(order.get("cargo_ids") or ())
                if not order_cargo_ids:
                    order_quantity = int(order.get("quantity") or 0)
                    order_cargo_ids = {
                        f"{order_id}-{index}" for index in range(1, order_quantity + 1)
                    }
                released_count = sum(1 for cid in released_here if cid in order_cargo_ids)
                order_quantities[order_id] += max(0, int(quantity) - released_count)
            order_quantities.update(task.get("manual_loaded_quantities") or {})
            vehicle_counts.update(candidate.vehicle_type_ids)
            cargo_ids.update(
                str(row.get("cargo_id") or "")
                for row in (
                    *candidate.placements,
                    *(task.get("manual_placements") or ()),
                )
                if str(row.get("cargo_id") or "")
                and str(row.get("cargo_id") or "") not in self._released_reserved_cargo_ids
            )
        return {
            "order_quantities": dict(order_quantities),
            "vehicle_counts": dict(vehicle_counts),
            "cargo_ids": sorted(cargo_ids),
        }

    def release_reserved_cargo(
        self,
        task_id: str,
        *,
        cargo_ids: list[str] | tuple[str, ...],
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        """Release only planned cargo that has not physically been loaded."""
        command, replay, task = self._task_command(
            task_id,
            "RESERVED_RELEASE",
            idempotency_key,
            actor,
            {"cargo_ids": sorted({str(value).strip() for value in cargo_ids})},
        )
        if replay is not None:
            return replay
        if task is None:
            return self._remember(idempotency_key, command, {"status": "TASK_NOT_FOUND"})
        requested = tuple(command["cargo_ids"])
        if not requested:
            return self._remember(
                idempotency_key,
                command,
                {"status": "INVALID_INPUT", "reason": "cargo_ids_required"},
            )
        if task["status"] in {"SEALED", "SIMULATED_DISPATCH"}:
            return self._remember(
                idempotency_key, command, {"status": "INVALID_STATE", "reason": "task_closed"}
            )
        planned = {str(row.get("cargo_id") or "") for row in task["candidate"].placements}
        loaded = {str(value) for value in task["loaded_cargo_ids"]}
        if any(value not in planned for value in requested):
            return self._remember(idempotency_key, command, {"status": "CARGO_NOT_RESERVED"})
        if set(requested) & loaded:
            return self._remember(
                idempotency_key,
                command,
                {"status": "CARGO_ALREADY_LOADED", "cargo_ids": sorted(set(requested) & loaded)},
            )
        already = set(requested) & self._released_reserved_cargo_ids
        if already:
            return self._remember(
                idempotency_key,
                command,
                {"status": "RESERVATION_ALREADY_RELEASED", "cargo_ids": sorted(already)},
            )
        self._released_reserved_cargo_ids.update(requested)
        self.scenario_version += 1
        return self._remember(
            idempotency_key,
            command,
            {
                "status": "RESERVED_RELEASED",
                "task_id": task_id,
                "cargo_ids": list(requested),
                "scenario_version": self.scenario_version,
            },
        )

    @staticmethod
    def _candidate_selection(proposal: ProposalSet) -> dict[str, Any]:
        safe_statuses = {
            "SAFE_FOR_CONFIRMATION",
            "SAFE_FOR_OPERATOR_CONFIRMATION",
        }
        candidates = []
        for candidate in proposal.candidates:
            candidates.append(
                {
                    "candidate_id": candidate.candidate_id,
                    "plan_signature": candidate.candidate_sha256,
                    "post_check": deepcopy(list(candidate.post_check)),
                    "economics": {field: MoneyAmount.missing() for field in ECONOMIC_FIELDS},
                    "metrics": {
                        "volume_utilization": candidate.volume_utilization,
                    },
                    "manual_review_required": candidate.status not in safe_statuses,
                }
            )
        return select_safe_top3(candidates)

    def _capture_dispatch_snapshot(
        self,
        *,
        fact_package: Mapping[str, Any],
        proposal_set: ProposalSet,
        trigger_event_id: str,
        trigger_event_type: str,
        trigger_sequence: int,
    ):
        builder = self._decision_snapshot_builder
        if builder is not None:
            return builder(
                fact_package=fact_package,
                proposal_set=proposal_set,
                trigger_event_id=trigger_event_id,
                trigger_event_type=trigger_event_type,
                trigger_sequence=trigger_sequence,
            )
        snapshot_key = canonical_sha256(
            {
                "fact_package_sha256": fact_package["fact_package_sha256"],
                "proposal_selection_sha256": proposal_set.selection_sha256,
                "trigger_event_id": trigger_event_id,
                "trigger_event_type": trigger_event_type,
                "trigger_sequence": trigger_sequence,
            }
        )
        return capture_simulation_decision_snapshot(
            fact_package=fact_package,
            candidate_selection=self._candidate_selection(proposal_set),
            snapshot_id=f"SNAP-{snapshot_key[:16]}",
            batch_id=f"BATCH-{snapshot_key[16:32]}",
            trigger_event_id=trigger_event_id,
            trigger_event_type=trigger_event_type,
            trigger_sequence=trigger_sequence,
        )

    def _validate_dispatch_snapshot_proposal(
        self,
        proposal: ProposalSet,
    ) -> ProposalSet:
        candidates = []
        policy_versions = []
        for candidate in proposal.candidates:
            if not candidate.loaded_quantities_dict or not candidate.vehicle_type_ids:
                continue
            validated = self.planning_adapter.validate_allocation(
                self.session,
                order_quantities=candidate.loaded_quantities_dict,
                vehicle_instance_ids=candidate.vehicle_instance_ids,
                vehicle_type_ids=candidate.vehicle_type_ids,
                reservations=self.reservations(),
            )
            if len(validated.candidates) != 1:
                raise ValueError("dispatch_snapshot_validation_candidate_count_invalid")
            candidates.append(validated.candidates[0])
            policy_versions.append(validated.policy_version)
        return ProposalSet.create(
            source_state_sha256=proposal.source_state_sha256,
            policy_version="+".join(sorted(set(policy_versions))) or proposal.policy_version,
            candidates=tuple(candidates),
            generated_at=proposal.generated_at,
        )

    @staticmethod
    def _allocation_quantities(snapshot, alternative) -> dict[str, int]:
        selected = set(alternative.current_cargo_ids)
        quantities: dict[str, int] = {}
        for order in snapshot.active_orders:
            order_id = str(order.get("order_id") or "")
            cargo_ids = {str(value) for value in order.get("cargo_ids") or ()}
            quantity = len(selected & cargo_ids)
            if quantity:
                quantities[order_id] = quantity
        if sum(quantities.values()) != len(selected):
            raise ValueError("dispatch_advice_cargo_reference_invalid")
        if set(quantities) != set(alternative.current_order_ids):
            raise ValueError("dispatch_advice_order_reference_invalid")
        return quantities

    def refresh_dispatch_advice(
        self,
        *,
        trigger_event_id,
        trigger_event_type,
        trigger_sequence,
        actor="system",
        persist=True,
    ) -> DispatchAdvice:
        if not self._rolling_dispatch_config.enabled:
            raise RuntimeError("rolling_dispatch_feature_disabled")
        actor_id = str(actor or "").strip()
        if not actor_id:
            raise ValueError("actor_required")
        event_id = str(trigger_event_id or "").strip()
        event_type = str(trigger_event_type or "").strip().upper()
        if not event_id:
            raise ValueError("trigger_event_id_required")
        if isinstance(trigger_sequence, bool) or not isinstance(trigger_sequence, int):
            raise ValueError("trigger_sequence_positive_integer_required")
        self._begin_command()
        command = {
            "action": "REFRESH_DISPATCH_ADVICE",
            "trigger_event_id": event_id,
            "trigger_event_type": event_type,
            "trigger_sequence": trigger_sequence,
            "actor": actor_id,
        }
        try:
            fact_package = self._fact_package(include_dispatch_decision=False)
            proposal_source_sha256 = simulation_state_sha256(
                self.session,
                reservations=self.reservations(),
            )
            generated_at = str(fact_package["simulated_at"])
            preliminary_proposal = ProposalSet.create(
                source_state_sha256=proposal_source_sha256,
                policy_version="rolling-current-capacity-v1",
                candidates=(),
                generated_at=generated_at,
            )
            preliminary_snapshot = self._capture_dispatch_snapshot(
                fact_package=fact_package,
                proposal_set=preliminary_proposal,
                trigger_event_id=event_id,
                trigger_event_type=event_type,
                trigger_sequence=trigger_sequence,
            )
            prepared_validation = self.rolling_dispatch_advisor.prepare_current_candidate(
                preliminary_snapshot
            )
            prepared_candidates = ()
            if prepared_validation is not None:
                candidate = prepared_validation.validated_candidate
                if candidate is None:
                    raise ValueError("dispatch_prepared_candidate_evidence_required")
                prepared_candidates = (candidate,)
            proposal = ProposalSet.create(
                source_state_sha256=proposal_source_sha256,
                policy_version="rolling-current-capacity-v1",
                candidates=prepared_candidates,
                generated_at=generated_at,
            )
            snapshot = self._capture_dispatch_snapshot(
                fact_package=fact_package,
                proposal_set=proposal,
                trigger_event_id=event_id,
                trigger_event_type=event_type,
                trigger_sequence=trigger_sequence,
            )
            advice = self.rolling_dispatch_advisor.advise(
                snapshot,
                self._rolling_dispatch_config.horizons_minutes,
            )
            if not isinstance(advice, DispatchAdvice):
                raise ValueError("rolling_dispatch_advisor_result_invalid")
            if advice.source_snapshot_sha256 != snapshot.snapshot_sha256:
                raise ValueError("dispatch_advice_snapshot_hash_mismatch")
            if proposal.source_state_sha256 != simulation_state_sha256(
                self.session,
                reservations=self.reservations(),
            ):
                raise ValueError("dispatch_advice_source_state_changed")
            validated_candidates = []
            policy_versions = []
            for alternative in advice.alternatives:
                if alternative.action is not DecisionActionType.DISPATCH_NOW:
                    continue
                if alternative.candidate_id not in snapshot.safe_candidate_ids:
                    raise ValueError("dispatch_advice_candidate_not_in_snapshot")
                source_candidate = proposal.candidate(alternative.candidate_id)
                if source_candidate is None:
                    raise ValueError("dispatch_advice_candidate_not_in_proposal")
                if tuple(sorted(alternative.vehicle_type_ids)) != tuple(
                    sorted(source_candidate.vehicle_type_ids)
                ):
                    raise ValueError("dispatch_advice_candidate_vehicle_types_mismatch")
                if alternative.vehicle_instance_ids != source_candidate.vehicle_instance_ids:
                    raise ValueError("dispatch_advice_candidate_vehicle_instances_mismatch")
                expected_quantities = self._allocation_quantities(
                    snapshot,
                    alternative,
                )
                placement_cargo_ids = tuple(
                    sorted(str(row.get("cargo_id") or "") for row in source_candidate.placements)
                )
                if (
                    source_candidate.order_ids != alternative.current_order_ids
                    or source_candidate.loaded_quantities_dict != expected_quantities
                    or placement_cargo_ids != alternative.current_cargo_ids
                ):
                    raise ValueError("dispatch_advice_candidate_content_mismatch")
                if (
                    source_candidate.status
                    not in {
                        "SAFE_FOR_CONFIRMATION",
                        "SAFE_FOR_OPERATOR_CONFIRMATION",
                    }
                    or not source_candidate.placements
                ):
                    raise ValueError("dispatch_advice_candidate_not_commit_safe")
                if (
                    not source_candidate.post_check
                    or source_candidate.planner_result_sha256 is None
                ):
                    raise ValueError("dispatch_advice_candidate_evidence_incomplete")
                validated_candidates.append(source_candidate)
                policy_versions.append(proposal.policy_version)
            self._decision_ledger = self._decision_ledger.append_snapshot(snapshot)
            self._dispatch_advices[advice.advice_sha256] = advice
            if validated_candidates:
                self._validated_dispatch_proposals[advice.advice_sha256] = ProposalSet.create(
                    source_state_sha256=simulation_state_sha256(
                        self.session,
                        reservations=self.reservations(),
                    ),
                    policy_version="+".join(sorted(set(policy_versions))),
                    candidates=tuple(validated_candidates),
                    generated_at=proposal.generated_at,
                )
            self._current_advice_sha256 = advice.advice_sha256
            if persist:
                self._persist_result(
                    idempotency_key=None,
                    command=command,
                    result={
                        "status": advice.status.value,
                        "advice_sha256": advice.advice_sha256,
                        "source_snapshot_sha256": snapshot.snapshot_sha256,
                    },
                )
            else:
                self._command_before_state = None
            return advice
        except Exception:
            self._rollback_unpersisted()
            raise

    def current_dispatch_advice(self) -> DispatchAdvice | None:
        if self._current_advice_sha256 is None:
            return None
        advice = self._dispatch_advices[self._current_advice_sha256]
        snapshot = next(
            row
            for row in self._decision_ledger.snapshots
            if row.snapshot_sha256 == advice.source_snapshot_sha256
        )
        current_hash = self._fact_package(include_dispatch_decision=False)["fact_package_sha256"]
        if (
            current_hash == snapshot.source_replay_snapshot_sha256
            and self._dispatch_advice_now() <= advice.valid_until
        ):
            return advice
        return DispatchAdvice.create(
            status=DispatchAdviceStatus.STALE_ADVICE,
            source_snapshot_sha256=advice.source_snapshot_sha256,
            recommended_alternative_id=advice.recommended_alternative_id,
            alternatives=advice.alternatives,
            forecast_scenario_set_sha256=advice.forecast_scenario_set_sha256,
            economics_version=advice.economics_version,
            business_contract_version=advice.business_contract_version,
            solver_config_sha256=advice.solver_config_sha256,
            generated_at=advice.generated_at,
            valid_until=advice.valid_until,
            evidence_label=advice.evidence_label,
        )

    def _dispatch_advice_now(self) -> datetime:
        value = (
            self._simulation_datetime()
            if self._dispatch_advice_now_provider is None
            else self._dispatch_advice_now_provider()
        )
        if not isinstance(value, datetime):
            raise ValueError("dispatch_advice_now_datetime_required")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("dispatch_advice_now_timezone_required")
        return value

    def select_dispatch_action(
        self,
        *,
        advice_sha256,
        alternative_id,
        actor,
        reason_code,
        idempotency_key,
    ) -> dict[str, Any]:
        if not self._rolling_dispatch_config.enabled:
            raise RuntimeError("rolling_dispatch_feature_disabled")
        advice_hash = str(advice_sha256 or "").strip().upper()
        selected_id = str(alternative_id or "").strip()
        actor_id = str(actor or "").strip()
        reason = str(reason_code or "").strip()
        command = {
            "action": "SELECT_DISPATCH_ACTION",
            "advice_sha256": advice_hash,
            "alternative_id": selected_id,
            "actor": actor_id,
            "reason_code": reason,
        }
        self._begin_command()
        replay = self._idempotent_result(idempotency_key, command)
        if replay is not None:
            return replay

        def invalid(reason_value: str) -> dict[str, Any]:
            self._command_before_state = None
            return {"status": "INVALID_INPUT", "reason": reason_value}

        if not actor_id:
            return invalid("actor_required")
        if not reason:
            return invalid("reason_code_required")
        if re.fullmatch(r"[0-9A-F]{64}", advice_hash) is None:
            return invalid("advice_sha256_invalid")
        advice = self._dispatch_advices.get(advice_hash)
        if advice is None:
            return invalid("advice_not_found")
        if advice_hash != self._current_advice_sha256:
            self._command_before_state = None
            return {
                "status": "STALE_ADVICE",
                "execution_scope": "SIMULATION",
                "external_writeback_count": 0,
            }
        current = self.current_dispatch_advice()
        if current is None or current.status is DispatchAdviceStatus.STALE_ADVICE:
            self._command_before_state = None
            return {
                "status": "STALE_ADVICE",
                "execution_scope": "SIMULATION",
                "external_writeback_count": 0,
            }
        alternative = next(
            (item for item in advice.alternatives if item.alternative_id == selected_id),
            None,
        )
        if alternative is None:
            return invalid("alternative_not_found")
        snapshot = next(
            row
            for row in self._decision_ledger.snapshots
            if row.snapshot_sha256 == advice.source_snapshot_sha256
        )
        decision_id = f"DEC-{canonical_sha256(command)[:16]}"
        try:
            action = create_decision_action(
                snapshot,
                decision_id=decision_id,
                action=alternative.action,
                selected_candidate_id=alternative.candidate_id,
                wait_minutes=alternative.wait_minutes,
                actor_id=actor_id,
                reason_code=reason,
                decided_at=self._simulation_datetime(),
            )
            if alternative.action is DecisionActionType.WAIT:
                self._decision_ledger = self._decision_ledger.append_action(action)
                self.scenario_version += 1
                return self._remember(
                    idempotency_key,
                    command,
                    {
                        "status": "WAIT_RECORDED",
                        "decision_id": action.decision_id,
                        "action_sha256": action.action_sha256,
                        "scenario_version": self.scenario_version,
                        "execution_scope": "SIMULATION",
                        "external_writeback_count": 0,
                    },
                )
            if (
                alternative.action is not DecisionActionType.DISPATCH_NOW
                or alternative.feasibility_scope is not FeasibilityScope.CURRENT_3D_RULE_VERIFIED
            ):
                return invalid("alternative_not_selectable")
            proposal = self._validated_dispatch_proposals.get(advice_hash)
            candidate = proposal.candidate(alternative.candidate_id) if proposal else None
            if proposal is None or candidate is None:
                return invalid("validated_proposal_not_found")
            self._decision_ledger = self._decision_ledger.append_action(action)
            self._proposals = {proposal.proposal_set_id: proposal}
            committed = self._commit_loading_internal(
                proposal_set_id=proposal.proposal_set_id,
                candidate_id=candidate.candidate_id,
                candidate_sha256=candidate.candidate_sha256,
                expected_scenario_version=self.scenario_version,
                actor=actor_id,
                decision_action=action,
                advice_sha256=advice_hash,
            )
            if committed.get("status") != "RESERVED":
                self._rollback_unpersisted()
                return {
                    **committed,
                    "execution_scope": "SIMULATION",
                    "external_writeback_count": 0,
                    "idempotent_replay": False,
                }
            return self._remember(
                idempotency_key,
                command,
                {
                    **committed,
                    "decision_id": action.decision_id,
                    "action_sha256": action.action_sha256,
                    "execution_scope": "SIMULATION",
                    "external_writeback_count": 0,
                },
            )
        except Exception:
            self._rollback_unpersisted()
            raise

    def propose_decisions(
        self,
        *,
        candidate_limit: int = 3,
        actor: str = "system",
        persist: bool = True,
    ) -> ProposalSet:
        if persist:
            self._begin_command()
        else:
            self._command_before_state = None
        command = {
            "action": "PROPOSE_DECISIONS",
            "candidate_limit": int(candidate_limit),
            "actor": str(actor).strip() or "system",
        }
        try:
            proposal = self.planning_adapter.propose(
                self.session,
                candidate_limit=candidate_limit,
                reservations=self.reservations(),
            )
            self._proposals = {proposal.proposal_set_id: proposal}
            if persist:
                self._persist_result(
                    idempotency_key=None,
                    command=command,
                    result={
                        "status": "PROPOSED",
                        "proposal_set_id": proposal.proposal_set_id,
                        "selection_sha256": proposal.selection_sha256,
                        "candidate_count": len(proposal.candidates),
                    },
                )
            return proposal
        except Exception:
            self._rollback_unpersisted()
            raise

    def evaluate_online_loading(
        self,
        *,
        trigger_event_type: str,
        candidate_limit: int = 3,
        actor: str = "simulation-policy",
    ) -> dict[str, Any]:
        """Evaluate one arrival-driven loading decision without committing it."""
        trigger = str(trigger_event_type or "").upper()
        if trigger not in {"CARGO_READY", "VEHICLE_AVAILABLE"}:
            return {
                "status": "INVALID_INPUT",
                "reason_code": "UNSUPPORTED_ONLINE_TRIGGER",
                "trigger_event_type": trigger,
            }
        pending = list(self.session.pool.pending(self.session.day, self.session.hour))
        if not pending:
            return {
                "status": "WAITING",
                "reason_code": "WAITING_FOR_CARGO",
                "trigger_event_type": trigger,
            }
        available = sum(
            max(0, int(count) - int(self.reservations()["vehicle_counts"].get(vehicle_id, 0)))
            for vehicle_id, count in (self.session.engine.vehicle_availability or {}).items()
        )
        if available <= 0:
            return {
                "status": "WAITING",
                "reason_code": "WAITING_FOR_VEHICLE",
                "trigger_event_type": trigger,
                "pending_piece_count": sum(int(row.get("quantity") or 0) for row in pending),
            }
        proposal = self.propose_decisions(
            candidate_limit=candidate_limit,
            actor=actor,
            persist=False,
        )
        confirmable = next(
            (
                candidate
                for candidate in proposal.candidates
                if candidate.status
                in {
                    "SAFE_FOR_CONFIRMATION",
                    "SAFE_FOR_OPERATOR_CONFIRMATION",
                }
            ),
            None,
        )
        if confirmable is not None:
            return {
                "status": "CANDIDATE_READY",
                "reason_code": "ARRIVAL_DRIVEN_SAFE_CANDIDATE",
                "trigger_event_type": trigger,
                "proposal_set_id": proposal.proposal_set_id,
                "candidate_id": confirmable.candidate_id,
                "candidate_status": confirmable.status,
                "selected_piece_count": confirmable.selected_piece_count,
            }
        statuses = {candidate.status for candidate in proposal.candidates}
        if statuses == {"REJECTED_HARD_RULE"}:
            reason = "HARD_RULE_REJECTED"
        elif statuses:
            reason = "MANUAL_REVIEW_REQUIRED"
        else:
            reason = "WAITING_FOR_SPACE"
        return {
            "status": "WAITING",
            "reason_code": reason,
            "trigger_event_type": trigger,
            "candidate_statuses": sorted(statuses),
        }

    def _idempotent_result(
        self,
        key: str,
        command: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        normalized = str(key).strip()
        if not normalized:
            self._command_before_state = None
            return {"status": "INVALID_INPUT", "reason": "idempotency_key_required"}
        command_sha256 = canonical_sha256(command)
        existing = self._idempotency.get(normalized)
        if existing is None:
            return None
        if existing[0] != command_sha256:
            self._command_before_state = None
            return {"status": "IDEMPOTENCY_CONFLICT", "idempotent_replay": False}
        self._command_before_state = None
        return {**deepcopy(existing[1]), "idempotent_replay": True}

    def _remember(
        self,
        key: str,
        command: Mapping[str, Any],
        result: Mapping[str, Any],
    ) -> dict[str, Any]:
        value = {**dict(result), "idempotent_replay": False}
        self._idempotency[str(key).strip()] = (
            canonical_sha256(command),
            deepcopy(value),
        )
        self._persist_result(
            idempotency_key=str(key).strip(),
            command=command,
            result=value,
        )
        return value

    def _prune_clock_idempotency(self, *, keep: int = 1) -> None:
        clock_entries = []
        for key, (_, result) in self._idempotency.items():
            target = result.get("target") if isinstance(result, Mapping) else None
            if not isinstance(target, Mapping) or "day" not in target or "hour" not in target:
                continue
            clock_entries.append(
                (
                    int(target["day"]) * 1440 + int(round(float(target["hour"]) * 60)),
                    key,
                )
            )
        retained = {key for _, key in sorted(clock_entries, reverse=True)[: max(int(keep), 0)]}
        for _, key in clock_entries:
            if key not in retained:
                self._idempotency.pop(key, None)

    def register_order_batch(
        self,
        orders: list[dict[str, Any]],
        *,
        idempotency_key: str,
        actor: str,
        use_csv_time: bool = False,
    ) -> dict[str, Any]:
        command = {
            "action": "REGISTER_ORDER_BATCH",
            "orders": deepcopy(orders),
            "use_csv_time": bool(use_csv_time),
            "actor": str(actor).strip(),
        }
        self._begin_command()
        replay = self._idempotent_result(idempotency_key, command)
        if replay is not None:
            return replay
        if not command["actor"]:
            return self._remember(
                idempotency_key,
                command,
                {"status": "INVALID_INPUT", "reason": "actor_required"},
            )
        try:
            added = self.session.add_order_batch(deepcopy(orders), use_csv_time=bool(use_csv_time))
            self.scenario_version += 1
            return self._remember(
                idempotency_key,
                command,
                {
                    "status": "ORDERS_REGISTERED",
                    "added": int(added.get("added") or 0),
                    "scenario_version": self.scenario_version,
                },
            )
        except Exception:
            self._rollback_unpersisted()
            raise

    def register_vehicles(
        self,
        vehicle_type_id: str,
        count: int,
        *,
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        command = {
            "action": "REGISTER_VEHICLES",
            "vehicle_type_id": str(vehicle_type_id),
            "count": int(count),
            "actor": str(actor).strip(),
        }
        self._begin_command()
        replay = self._idempotent_result(idempotency_key, command)
        if replay is not None:
            return replay
        if not command["actor"]:
            return self._remember(
                idempotency_key,
                command,
                {"status": "INVALID_INPUT", "reason": "actor_required"},
            )
        try:
            availability = self.session.add_vehicles(command["vehicle_type_id"], command["count"])
            self.scenario_version += 1
            return self._remember(
                idempotency_key,
                command,
                {
                    "status": "VEHICLES_REGISTERED",
                    "vehicle_availability": availability,
                    "scenario_version": self.scenario_version,
                },
            )
        except Exception:
            self._rollback_unpersisted()
            raise

    def advance_clock(
        self,
        day: int,
        hour: float,
        *,
        idempotency_key: str,
        actor: str,
        persist: bool = True,
    ) -> dict[str, Any]:
        command = {
            "action": "ADVANCE_CLOCK",
            "day": int(day),
            "hour": float(hour),
            "actor": str(actor).strip(),
        }
        if persist:
            self._begin_command()
            replay = self._idempotent_result(idempotency_key, command)
            if replay is not None:
                return replay
        else:
            self._command_before_state = None
        try:
            self._prune_clock_idempotency(keep=1)
            result = self.session.advance_to(command["day"], command["hour"])
            self.scenario_version += 1
            if not persist:
                return {
                    **result,
                    "scenario_version": self.scenario_version,
                    "idempotent_replay": False,
                }
            return self._remember(
                idempotency_key,
                command,
                {
                    **result,
                    "scenario_version": self.scenario_version,
                },
            )
        except Exception:
            self._rollback_unpersisted()
            raise

    def synchronize_event_clock(self, day: int, hour: float) -> dict[str, Any]:
        """Align to an exogenous event without emitting scan or day-end actions."""
        target_day = int(day)
        target_hour = float(hour)
        if target_day < 1 or not 0.0 <= target_hour < 24.0:
            return {"status": "INVALID_EVENT_TIME"}
        before = (int(self.session.day), float(self.session.hour))
        target = (target_day, target_hour)
        if target < before:
            return {"status": "REJECTED_BACKWARD"}
        if target == before:
            return {"status": "UNCHANGED", "day": target_day, "hour": target_hour}
        self.session.day = target_day
        self.session.hour = target_hour
        self.scenario_version += 1
        return {
            "status": "SYNCHRONIZED",
            "day": target_day,
            "hour": target_hour,
            "scenario_version": self.scenario_version,
        }

    def close_business_day(
        self,
        *,
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        command = {
            "action": "CLOSE_BUSINESS_DAY",
            "actor": str(actor).strip(),
        }
        self._begin_command()
        replay = self._idempotent_result(idempotency_key, command)
        if replay is not None:
            return replay
        try:
            closed_day = self.session.day
            self.session.end_day()
            released = self.session.release_unused_vehicles()
            self.scenario_version += 1
            return self._remember(
                idempotency_key,
                command,
                {
                    "status": "BUSINESS_DAY_CLOSED",
                    "closed_day": closed_day,
                    "released_vehicles": released,
                    "scenario_version": self.scenario_version,
                },
            )
        except Exception:
            self._rollback_unpersisted()
            raise

    def proposal_sets(self) -> tuple[ProposalSet, ...]:
        return tuple(self._proposals.values())

    def latest_proposal(self) -> ProposalSet | None:
        return next(reversed(self._proposals.values()), None) if self._proposals else None

    @property
    def storage_revision(self) -> int:
        return self._storage_revision

    def _next_time(self) -> datetime:
        simulated_at = self._simulation_datetime()
        self._last_event_at = max(
            simulated_at,
            self._last_event_at + timedelta(microseconds=1),
        )
        return self._last_event_at

    def _simulation_datetime(self) -> datetime:
        """Map the session business clock to a deterministic local timestamp."""
        if self._simulation_datetime_provider is not None:
            value = self._simulation_datetime_provider()
            if not isinstance(value, datetime):
                raise ValueError("simulation_datetime_provider_datetime_required")
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("simulation_datetime_provider_timezone_required")
            return value
        day = max(1, int(getattr(self.session, "day", 1)))
        hour = float(getattr(self.session, "hour", 0.0))
        base = datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=8)))
        return base + timedelta(days=day - 1, hours=hour)

    @staticmethod
    def _vehicle_ids(candidate: CandidateProposal) -> tuple[str, ...]:
        values = sorted({str(row.get("vehicle_id") or "") for row in candidate.placements})
        return tuple(value for value in values if value)

    @staticmethod
    def _candidate_vehicle_type_by_instance(
        candidate: CandidateProposal,
    ) -> dict[str, str]:
        instance_ids = tuple(candidate.vehicle_instance_ids)
        type_ids = tuple(candidate.vehicle_type_ids)
        if len(instance_ids) != len(type_ids) or len(set(instance_ids)) != len(instance_ids):
            raise ValueError("simulation_candidate_vehicle_identity_invalid")
        return dict(zip(instance_ids, type_ids))

    def _append(self, task: dict[str, Any], vehicle_id: str, event_type, payload=None):
        events = task["events"].setdefault(vehicle_id, [])
        cache_key = (str(task["task_id"]), str(vehicle_id))
        verified_snapshot = self._load_snapshot_cache.get(cache_key)
        if verified_snapshot is None:
            verified_snapshot = replay_load_events(events, vehicle_id=vehicle_id)
        result = append_load_event(
            events,
            event_id=f"{task['task_id']}:{vehicle_id}:{len(events) + 1}:{event_type.value}",
            vehicle_id=vehicle_id,
            event_type=event_type,
            occurred_at=self._next_time(),
            expected_version=len(events),
            payload=payload or {},
            verified_snapshot=verified_snapshot,
        )
        if not result.idempotent_replay:
            events.append(result.event)
        self._load_snapshot_cache[cache_key] = result.snapshot
        return result.snapshot

    def commit_loading(
        self,
        *,
        proposal_set_id: str,
        candidate_id: str,
        candidate_sha256: str,
        expected_scenario_version: int,
        idempotency_key: str,
        actor: str,
        audit_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        actor_id = str(actor).strip()
        if (
            actor_id.startswith(AUTOMATIC_ECONOMIC_OVERRIDE_ACTOR)
            and actor_id != AUTOMATIC_ECONOMIC_OVERRIDE_ACTOR
        ):
            raise ValueError("simulation_automatic_audit_actor_invalid")
        if (actor_id == AUTOMATIC_ECONOMIC_OVERRIDE_ACTOR) != (audit_context is not None):
            raise ValueError("simulation_automatic_audit_binding_invalid")
        normalized_audit = None
        if audit_context is not None:
            if actor_id != AUTOMATIC_ECONOMIC_OVERRIDE_ACTOR:
                raise ValueError("simulation_automatic_audit_actor_invalid")
            normalized_audit = normalize_automatic_audit_context(
                audit_context,
                optimization_gate=self._rolling_dispatch_config.optimization_gate,
            )
        self._begin_command()
        command = {
            "action": "COMMIT_LOADING",
            "proposal_set_id": proposal_set_id,
            "candidate_id": candidate_id,
            "candidate_sha256": candidate_sha256,
            "expected_scenario_version": int(expected_scenario_version),
            "actor": actor_id,
        }
        if normalized_audit is not None:
            command["audit_context"] = normalized_audit
        replay = self._idempotent_result(idempotency_key, command)
        if replay is not None:
            return replay
        if not command["actor"]:
            return self._remember(
                idempotency_key, command, {"status": "INVALID_INPUT", "reason": "actor_required"}
            )
        try:
            result = self._commit_loading_internal(
                proposal_set_id=proposal_set_id,
                candidate_id=candidate_id,
                candidate_sha256=candidate_sha256,
                expected_scenario_version=expected_scenario_version,
                actor=command["actor"],
                audit_context=command.get("audit_context"),
            )
            return self._remember(idempotency_key, command, result)
        except Exception:
            self._rollback_unpersisted()
            raise

    def _commit_loading_internal(
        self,
        *,
        proposal_set_id: str,
        candidate_id: str,
        candidate_sha256: str,
        expected_scenario_version: int,
        actor: str,
        decision_action=None,
        advice_sha256: str | None = None,
        audit_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if int(expected_scenario_version) != self.scenario_version:
            return {"status": "VERSION_CONFLICT", "scenario_version": self.scenario_version}
        proposal = self._proposals.get(proposal_set_id)
        candidate = proposal.candidate(candidate_id) if proposal else None
        if proposal is None or candidate is None:
            return {"status": "CANDIDATE_NOT_FOUND"}
        if audit_context is not None:
            if (
                actor != AUTOMATIC_ECONOMIC_OVERRIDE_ACTOR
                or candidate.status != "SAFE_FOR_OPERATOR_CONFIRMATION"
                or candidate.gate_reason != "non_positive_benefit"
                or self._rolling_dispatch_config.execution_scope != "SIMULATION"
                or self._rolling_dispatch_config.writeback_enabled is not False
            ):
                raise ValueError("simulation_automatic_economic_override_invalid")
            validate_automatic_economic_override_rule_evidence(candidate)
        current_hash = simulation_state_sha256(
            self.session,
            reservations=self.reservations(),
        )
        if proposal.source_state_sha256 != current_hash:
            return {"status": "STALE_CANDIDATE"}
        if candidate.candidate_sha256 != str(candidate_sha256):
            return {"status": "CANDIDATE_HASH_MISMATCH"}
        if candidate.status not in {
            "SAFE_FOR_CONFIRMATION",
            "SAFE_FOR_OPERATOR_CONFIRMATION",
        }:
            return {
                "status": "CANDIDATE_REQUIRES_REVIEW",
                "candidate_status": candidate.status,
            }
        if not candidate.placements:
            return {"status": "CANDIDATE_HAS_NO_PLACEMENTS"}
        reserved = self.reservations()
        candidate_cargo_ids = {str(row.get("cargo_id") or "") for row in candidate.placements}
        if candidate_cargo_ids & set(reserved["cargo_ids"]):
            return {"status": "CARGO_ID_ALREADY_RESERVED"}
        if candidate_cargo_ids & self._released_reserved_cargo_ids:
            return {"status": "CARGO_RESERVATION_RELEASED"}
        for order_id, quantity in candidate.loaded_quantities:
            order = self.session.pool.orders.get(order_id)
            available = int((order or {}).get("quantity") or 0) - int(
                reserved["order_quantities"].get(order_id, 0)
            )
            if available < quantity:
                return {"status": "CARGO_ALREADY_RESERVED", "order_id": order_id}
        needed = Counter(candidate.vehicle_type_ids)
        availability = self.session.engine.vehicle_availability or {}
        for vehicle_type_id, count in needed.items():
            free = int(availability.get(vehicle_type_id, 0)) - int(
                reserved["vehicle_counts"].get(vehicle_type_id, 0)
            )
            if free < count:
                return {
                    "status": "VEHICLE_UNAVAILABLE",
                    "vehicle_type_id": vehicle_type_id,
                }
        task_signature_body = {
            "proposal_set_id": proposal_set_id,
            "candidate_id": candidate_id,
            "candidate_sha256": candidate_sha256,
            "scenario_version": self.scenario_version,
        }
        if decision_action is not None:
            task_signature_body["decision_id"] = decision_action.decision_id
        task_signature = canonical_sha256(task_signature_body)
        task_id = f"LOAD-{task_signature[:16]}"
        task = {
            "task_id": task_id,
            "candidate": candidate,
            "proposal_set_id": proposal_set_id,
            "status": "RESERVED",
            "actor": actor,
            "events": {},
            "loaded_cargo_ids": set(),
            "manual_placements": [],
            "manual_adjustments": [],
            "manual_loaded_quantities": {},
            "review": None,
            "approval": None,
            "decision_package": None,
            "decision_package_sha256": None,
            "decision_package_status": "NOT_BOUND",
            "decision_package_error": None,
        }
        if audit_context is not None:
            task["audit_context"] = deepcopy(dict(audit_context))
        if decision_action is not None:
            task["decision_id"] = decision_action.decision_id
            task["action_sha256"] = decision_action.action_sha256
            task["advice_sha256"] = str(advice_sha256 or "") or None
        for vehicle_id in self._vehicle_ids(candidate):
            self._append(
                task,
                vehicle_id,
                LoadEventType.RESERVE,
                {
                    "proposal_set_id": proposal_set_id,
                    "candidate_id": candidate_id,
                    "candidate_sha256": candidate_sha256,
                    "actor": actor,
                    **(
                        {"audit_context": deepcopy(dict(audit_context))}
                        if audit_context is not None
                        else {}
                    ),
                },
            )
        self._bind_decision_package(task)
        self._tasks[task_id] = task
        self.scenario_version += 1
        return {
            "status": "RESERVED",
            "task_id": task_id,
            "scenario_version": self.scenario_version,
        }

    def _bind_decision_package(self, task: dict[str, Any]) -> None:
        try:
            package = build_task_decision_package(
                task,
                lane=self.session.lane,
                orders=self.session.pool.orders,
                generated_at=self._simulation_datetime(),
            )
        except DecisionPackageBindingError as exc:
            task["decision_package"] = None
            task["decision_package_sha256"] = None
            task["decision_package_status"] = "BLOCKED"
            task["decision_package_error"] = str(exc)
            return
        task["decision_package"] = package
        task["decision_package_sha256"] = package["simulation_binding"]["decision_package_sha256"]
        task["decision_package_status"] = "BOUND"
        task["decision_package_error"] = None

    def _task_command(
        self,
        task_id: str,
        action: str,
        idempotency_key: str,
        actor: str,
        extra: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
        self._begin_command()
        command = {
            "action": action,
            "task_id": str(task_id),
            "actor": str(actor).strip(),
            **dict(extra or {}),
        }
        replay = self._idempotent_result(idempotency_key, command)
        task = self._tasks.get(str(task_id))
        return command, replay, task

    def start_loading(self, task_id: str, *, idempotency_key: str, actor: str) -> dict[str, Any]:
        command, replay, task = self._task_command(task_id, "START_LOADING", idempotency_key, actor)
        if replay is not None:
            return replay
        if task is None:
            return self._remember(idempotency_key, command, {"status": "TASK_NOT_FOUND"})
        if task["status"] != "RESERVED":
            return self._remember(idempotency_key, command, {"status": "INVALID_STATE"})
        for vehicle_id in task["events"]:
            self._append(task, vehicle_id, LoadEventType.START_LOADING, {"actor": actor})
        task["status"] = "LOADING"
        self.scenario_version += 1
        return self._remember(
            idempotency_key,
            command,
            {
                "status": "LOADING",
                "task_id": task_id,
                "scenario_version": self.scenario_version,
            },
        )

    def _loaded_volume(self, task: Mapping[str, Any]) -> float:
        loaded = task["loaded_cargo_ids"]
        planned = sum(
            float(row.get("dim_x_cm") or 0.0)
            * float(row.get("dim_y_cm") or 0.0)
            * float(row.get("dim_z_cm") or 0.0)
            / 1_000_000.0
            for row in task["candidate"].placements
            if row.get("cargo_id") in loaded
        )
        manual = sum(
            float(row.get("dim_x_cm") or 0.0)
            * float(row.get("dim_y_cm") or 0.0)
            * float(row.get("dim_z_cm") or 0.0)
            / 1_000_000.0
            for row in task.get("manual_placements") or []
            if row.get("cargo_id") in loaded
        )
        return planned + manual

    def load_next(
        self,
        task_id: str,
        *,
        count: int,
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        command, replay, task = self._task_command(
            task_id,
            "LOAD_NEXT",
            idempotency_key,
            actor,
            {"count": int(count)},
        )
        if replay is not None:
            return replay
        if task is None:
            return self._remember(idempotency_key, command, {"status": "TASK_NOT_FOUND"})
        if task["status"] not in {"LOADING", "PARTIALLY_LOCKED"}:
            return self._remember(idempotency_key, command, {"status": "INVALID_STATE"})
        pending = sorted(
            (
                row
                for row in task["candidate"].placements
                if row.get("cargo_id") not in task["loaded_cargo_ids"]
                and row.get("cargo_id") not in self._released_reserved_cargo_ids
            ),
            key=lambda row: (int(row.get("load_seq") or 0), str(row.get("cargo_id") or "")),
        )[: max(0, int(count))]
        for row in pending:
            vehicle_id = str(row["vehicle_id"])
            cargo_id = str(row["cargo_id"])
            self._append(
                task,
                vehicle_id,
                LoadEventType.LOAD_CARGO,
                {
                    "cargo_id": cargo_id,
                    "placement": deepcopy(row["placement"]),
                    "handling_method": str(row.get("handling_method") or "FORKLIFT"),
                    "locked": False,
                    "actor": actor,
                },
            )
            self._append(
                task,
                vehicle_id,
                LoadEventType.LOCK_CARGO,
                {
                    "cargo_id": cargo_id,
                    "actor": actor,
                },
            )
            task["loaded_cargo_ids"].add(cargo_id)
        task["status"] = "PARTIALLY_LOCKED" if task["loaded_cargo_ids"] else "LOADING"
        capacity = float(task["candidate"].capacity_volume_m3)
        utilization = self._loaded_volume(task) / capacity if capacity > 0 else 0.0
        review_recommended = utilization + 1e-12 >= self.review_volume_ratio or len(
            task["loaded_cargo_ids"]
        ) == len(task["candidate"].placements)
        self.scenario_version += 1
        return self._remember(
            idempotency_key,
            command,
            {
                "status": task["status"],
                "task_id": task_id,
                "loaded_count": len(task["loaded_cargo_ids"]),
                "volume_utilization": utilization,
                "review_recommended": review_recommended,
                "sealed": False,
                "dispatched": False,
                "scenario_version": self.scenario_version,
            },
        )

    def hold_loading(
        self,
        task_id: str,
        *,
        count: int,
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        """Load a bounded number of cargo items without sealing or dispatching."""
        command = {
            "action": "HOLD_LOADING",
            "task_id": str(task_id),
            "count": int(count),
            "actor": str(actor).strip(),
        }
        self._begin_command()
        replay = self._idempotent_result(idempotency_key, command)
        if replay is not None:
            return replay
        task = self._tasks.get(str(task_id).strip())
        if not command["actor"] or command["count"] <= 0:
            return self._remember(idempotency_key, command, {"status": "INVALID_INPUT"})
        if task is None:
            return self._remember(idempotency_key, command, {"status": "TASK_NOT_FOUND"})
        if task["status"] not in {"RESERVED", "LOADING", "PARTIALLY_LOCKED"}:
            return self._remember(
                idempotency_key, command, {"status": "INVALID_STATE", "reason": "task_not_holdable"}
            )
        try:
            if task["status"] == "RESERVED":
                started = self.start_loading(
                    str(task_id), idempotency_key=f"{idempotency_key}:start", actor=command["actor"]
                )
                if started.get("status") != "LOADING":
                    return self._remember(idempotency_key, command, started)
            loaded = self.load_next(
                str(task_id),
                count=command["count"],
                idempotency_key=f"{idempotency_key}:load",
                actor=command["actor"],
            )
            if loaded.get("status") not in {"LOADING", "PARTIALLY_LOCKED"}:
                return self._remember(idempotency_key, command, loaded)
            result = {
                **loaded,
                "status": "LOAD_AND_HOLD",
                "held": True,
                "sealed": False,
                "dispatched": False,
            }
            return self._remember(idempotency_key, command, result)
        except Exception:
            self._rollback_unpersisted()
            raise

    def resume_dispatch(
        self,
        task_id: str,
        *,
        approval: Mapping[str, Any],
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        """Seal and dispatch a previously held loading task, exactly once."""
        command = {
            "action": "RESUME_DISPATCH",
            "task_id": str(task_id),
            "approval": deepcopy(dict(approval)),
            "actor": str(actor).strip(),
        }
        self._begin_command()
        replay = self._idempotent_result(idempotency_key, command)
        if replay is not None:
            return replay
        task = self._tasks.get(str(task_id).strip())
        if not command["actor"]:
            return self._remember(
                idempotency_key, command, {"status": "INVALID_INPUT", "reason": "actor_required"}
            )
        if task is None:
            return self._remember(idempotency_key, command, {"status": "TASK_NOT_FOUND"})
        if task["status"] not in {"LOADING", "PARTIALLY_LOCKED", "SEALED"}:
            return self._remember(
                idempotency_key, command, {"status": "INVALID_STATE", "reason": "task_not_held"}
            )
        try:
            if task["status"] != "SEALED":
                sealed = self.seal_after_review(
                    str(task_id),
                    review=command["approval"],
                    idempotency_key=f"{idempotency_key}:seal",
                    actor=command["actor"],
                )
                if sealed.get("status") != "SEALED":
                    return self._remember(idempotency_key, command, sealed)
            dispatched = self.approve_dispatch(
                str(task_id),
                approval=command["approval"],
                execution_scope="SIMULATION",
                idempotency_key=f"{idempotency_key}:dispatch",
                actor=command["actor"],
            )
            return self._remember(
                idempotency_key, command, {**dispatched, "resumed_from_hold": True}
            )
        except Exception:
            self._rollback_unpersisted()
            raise

    def _manual_vehicle_rows(self, task: Mapping[str, Any]) -> list[dict[str, Any]]:
        type_rows = {
            str(row.get("vehicle_type_id") or ""): row
            for row in self.session.lane.get("vehicle_types") or []
        }
        type_by_instance = self._candidate_vehicle_type_by_instance(task["candidate"])
        rows = []
        for vehicle_id in sorted(task["events"]):
            type_id = type_by_instance.get(vehicle_id)
            if type_id is None or type_id not in type_rows:
                raise ValueError(f"simulation_vehicle_type_not_found:{vehicle_id}")
            rows.append({**deepcopy(type_rows[type_id]), "vehicle_id": vehicle_id})
        return rows

    @staticmethod
    def _actual_placement_rows(task: Mapping[str, Any]) -> list[dict[str, Any]]:
        loaded = set(task["loaded_cargo_ids"])
        return [
            deepcopy(row)
            for row in (
                *task["candidate"].placements,
                *(task.get("manual_placements") or []),
            )
            if str(row.get("cargo_id") or "") in loaded
        ]

    def add_manual_cargo(
        self,
        task_id: str,
        *,
        cargo_id: str,
        vehicle_id: str,
        placement: Mapping[str, Any],
        reason: str,
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        """Post-check and append one operator-selected small cargo item."""
        placement_body = deepcopy(dict(placement))
        command, replay, task = self._task_command(
            task_id,
            "ADD_MANUAL_CARGO",
            idempotency_key,
            actor,
            {
                "cargo_id": str(cargo_id),
                "vehicle_id": str(vehicle_id),
                "placement": placement_body,
                "reason": str(reason).strip(),
            },
        )
        if replay is not None:
            return replay
        if task is None:
            return self._remember(idempotency_key, command, {"status": "TASK_NOT_FOUND"})
        if task["status"] not in {"LOADING", "PARTIALLY_LOCKED"}:
            return self._remember(idempotency_key, command, {"status": "INVALID_STATE"})
        if not str(actor).strip() or not command["reason"]:
            return self._remember(
                idempotency_key,
                command,
                {"status": "INVALID_INPUT", "reason_code": "ACTOR_AND_REASON_REQUIRED"},
            )
        try:
            normalized_placement = Placement.from_mapping(placement_body)
        except ValueError as exc:
            return self._remember(
                idempotency_key,
                command,
                {"status": "INVALID_INPUT", "reason_code": str(exc)},
            )
        if normalized_placement.resolution.value != "EXACT":
            return self._remember(
                idempotency_key,
                command,
                {"status": "INVALID_INPUT", "reason_code": "MANUAL_EXACT_PLACEMENT_REQUIRED"},
            )
        cargo_id = str(cargo_id).strip()
        if vehicle_id not in task["events"]:
            return self._remember(
                idempotency_key,
                command,
                {"status": "INVALID_INPUT", "reason_code": "TASK_VEHICLE_REQUIRED"},
            )
        if any(
            cargo_id in other["loaded_cargo_ids"]
            or any(cargo_id == row.get("cargo_id") for row in other["candidate"].placements)
            for other in self._tasks.values()
            if other["status"] != "SIMULATED_DISPATCH"
        ):
            return self._remember(
                idempotency_key,
                command,
                {"status": "CARGO_ALREADY_RESERVED", "cargo_id": cargo_id},
            )
        order_id = next(
            (
                value
                for value in sorted(self.session.pool.orders, key=len, reverse=True)
                if cargo_id.startswith(f"{value}-")
            ),
            None,
        )
        order = self.session.pool.orders.get(order_id) if order_id else None
        try:
            piece_index = int(cargo_id.rsplit("-", 1)[-1])
        except ValueError:
            piece_index = 0
        if order is None or piece_index < 1 or piece_index > int(order.get("quantity") or 0):
            return self._remember(
                idempotency_key,
                command,
                {"status": "INVALID_INPUT", "reason_code": "ARRIVED_PENDING_CARGO_REQUIRED"},
            )
        row = {
            "cargo_id": cargo_id,
            "vehicle_id": str(vehicle_id),
            "placement": normalized_placement.to_dict(),
            "dim_x_cm": float(order.get("unit_length_m") or 0.0) * 100.0,
            "dim_y_cm": float(order.get("unit_width_m") or 0.0) * 100.0,
            "dim_z_cm": float(order.get("unit_height_m") or 0.0) * 100.0,
            "load_seq": 1
            + max(
                (int(item.get("load_seq") or 0) for item in self._actual_placement_rows(task)),
                default=0,
            ),
            "handling_method": "MANUAL_FILL",
            "planned_or_actual": "ACTUAL",
        }
        report = validate_manual_adjustment(
            orders=self.session.pool.orders,
            vehicle_rows=self._manual_vehicle_rows(task),
            actual_rows=[*self._actual_placement_rows(task), row],
        )
        if report["status"] in {"BLOCKED", "INVALID_INPUT"}:
            return self._remember(
                idempotency_key,
                command,
                {
                    "status": "ADJUSTMENT_BLOCKED",
                    "reason_code": "RULE_POST_CHECK_FAILED",
                    "rule_report": report,
                },
            )
        self._append(
            task,
            vehicle_id,
            LoadEventType.LOAD_CARGO,
            {
                "cargo_id": cargo_id,
                "placement": row["placement"],
                "handling_method": "MANUAL_FILL",
                "locked": False,
                "actor": actor,
                "reason": command["reason"],
                "planned_or_actual": "ACTUAL",
            },
        )
        self._append(
            task,
            vehicle_id,
            LoadEventType.LOCK_CARGO,
            {
                "cargo_id": cargo_id,
                "actor": actor,
                "planned_or_actual": "ACTUAL",
            },
        )
        task["loaded_cargo_ids"].add(cargo_id)
        task["manual_placements"].append(row)
        task["manual_loaded_quantities"][order_id] = (
            int(task["manual_loaded_quantities"].get(order_id, 0)) + 1
        )
        adjustment = {
            "cargo_id": cargo_id,
            "vehicle_id": vehicle_id,
            "actor": actor,
            "reason": command["reason"],
            "placement": row["placement"],
            "rule_report_sha256": report["report_sha256"],
            "simulated_at": self._last_event_at.isoformat(),
        }
        task["manual_adjustments"].append(adjustment)
        task["status"] = "PARTIALLY_LOCKED"
        self.scenario_version += 1
        return self._remember(
            idempotency_key,
            command,
            {
                "status": "OPERATOR_ADJUSTED",
                "task_id": task_id,
                "adjustment": deepcopy(adjustment),
                "rule_report": report,
                "scenario_version": self.scenario_version,
            },
        )

    def seal_after_review(
        self,
        task_id: str,
        *,
        review: Mapping[str, Any],
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        review_body = deepcopy(dict(review))
        command, replay, task = self._task_command(
            task_id,
            "SEAL_AFTER_REVIEW",
            idempotency_key,
            actor,
            {"review": review_body},
        )
        if replay is not None:
            return replay
        if task is None:
            return self._remember(idempotency_key, command, {"status": "TASK_NOT_FOUND"})
        if not review_body.get("approved"):
            return self._remember(idempotency_key, command, {"status": "REVIEW_REJECTED"})
        if task["status"] != "PARTIALLY_LOCKED" or not task["loaded_cargo_ids"]:
            return self._remember(idempotency_key, command, {"status": "INVALID_STATE"})
        for vehicle_id, events in task["events"].items():
            snapshot = replay_load_events(events, vehicle_id=vehicle_id)
            if snapshot.cargo:
                self._append(
                    task,
                    vehicle_id,
                    LoadEventType.SEAL,
                    {
                        "actor": actor,
                        "review": review_body,
                    },
                )
        task["status"] = "SEALED"
        task["review"] = {**review_body, "actor": actor}
        self.scenario_version += 1
        return self._remember(
            idempotency_key,
            command,
            {
                "status": "SEALED",
                "task_id": task_id,
                "scenario_version": self.scenario_version,
            },
        )

    def _loaded_order_cargo_ids(
        self,
        task: Mapping[str, Any],
    ) -> dict[str, list[str]]:
        order_ids = sorted(self.session.pool.orders, key=len, reverse=True)
        explicit_owners: dict[str, str] = {}
        for order_id in order_ids:
            raw_ids = self.session.pool.orders[order_id].get("cargo_ids")
            if raw_ids is None:
                continue
            for cargo_id in raw_ids:
                cargo_id = str(cargo_id)
                if cargo_id in explicit_owners:
                    raise ValueError("dispatch_cargo_ids_order_ambiguous")
                explicit_owners[cargo_id] = order_id

        cargo_ids_by_order: dict[str, list[str]] = {}
        for cargo_id in sorted(task["loaded_cargo_ids"]):
            order_id = explicit_owners.get(cargo_id)
            if order_id is None:
                order_id = next(
                    (
                        value
                        for value in order_ids
                        if cargo_id.startswith(f"{value}-") and cargo_id[len(value) + 1 :].isdigit()
                    ),
                    None,
                )
            if order_id is None:
                raise ValueError("dispatch_cargo_ids_order_unknown")
            cargo_ids_by_order.setdefault(order_id, []).append(cargo_id)
        return cargo_ids_by_order

    @staticmethod
    def _dispatch_events(task: Mapping[str, Any]):
        return tuple(
            event
            for events in task["events"].values()
            for event in events
            if event.event_type is LoadEventType.DISPATCH
        )

    @classmethod
    def _dispatched_vehicle_type_ids(cls, task: Mapping[str, Any]) -> tuple[str, ...]:
        candidate = task["candidate"]
        type_by_instance = cls._candidate_vehicle_type_by_instance(candidate)
        for row in candidate.placements:
            vehicle_id = str(row.get("vehicle_id") or "")
            vehicle_type_id = str(row.get("vehicle_type_id") or "")
            if not vehicle_type_id:
                continue
            if type_by_instance.get(vehicle_id) != vehicle_type_id:
                raise ValueError("simulation_dispatch_vehicle_type_mapping_invalid")

        resolved = []
        for vehicle_id in sorted({event.vehicle_id for event in cls._dispatch_events(task)}):
            vehicle_type_id = type_by_instance.get(vehicle_id)
            if vehicle_type_id is None:
                raise ValueError("simulation_dispatch_vehicle_type_mapping_invalid")
            resolved.append(vehicle_type_id)
        return tuple(resolved)

    @staticmethod
    def _actual_dispatch_facts(task: Mapping[str, Any], snapshot):
        cargo_owners = {
            str(cargo_id): str(order["order_id"])
            for order in snapshot.active_orders
            for cargo_id in order.get("cargo_ids") or ()
        }
        order_ids = set(task["manual_loaded_quantities"])
        for events in task["events"].values():
            for event in events:
                if event.event_type is LoadEventType.LOAD_CARGO:
                    cargo_id = str(event.payload.get("cargo_id") or "")
                    order_id = cargo_owners.get(cargo_id)
                    if order_id is None:
                        raise ValueError("simulation_loaded_cargo_order_reference_invalid")
                    order_ids.add(order_id)
        dispatch_events = SimulationCoordinator._dispatch_events(task)
        vehicle_ids = tuple(sorted({event.vehicle_id for event in dispatch_events}))
        departure_at = (
            max(event.occurred_at for event in dispatch_events) if dispatch_events else None
        )
        return tuple(sorted(order_ids)), vehicle_ids, departure_at

    def approve_dispatch(
        self,
        task_id: str,
        *,
        approval: Mapping[str, Any],
        execution_scope: str,
        idempotency_key: str,
        actor: str,
    ) -> dict[str, Any]:
        approval_body = deepcopy(dict(approval))
        scope = str(execution_scope).upper()
        command, replay, task = self._task_command(
            task_id,
            "APPROVE_DISPATCH",
            idempotency_key,
            actor,
            {"approval": approval_body, "execution_scope": scope},
        )
        if replay is not None:
            return replay
        if task is None:
            return self._remember(idempotency_key, command, {"status": "TASK_NOT_FOUND"})
        if scope != "SIMULATION":
            return self._remember(
                idempotency_key, command, {"status": "PRODUCTION_DISPATCH_BLOCKED"}
            )
        if not approval_body.get("approved"):
            return self._remember(idempotency_key, command, {"status": "DISPATCH_REJECTED"})
        if task["status"] != "SEALED":
            return self._remember(idempotency_key, command, {"status": "INVALID_STATE"})
        try:
            for vehicle_id, events in task["events"].items():
                snapshot = replay_load_events(events, vehicle_id=vehicle_id)
                if snapshot.state is VehicleLoadState.SEALED:
                    self._append(
                        task,
                        vehicle_id,
                        LoadEventType.DISPATCH,
                        {
                            "actor": actor,
                            "execution_scope": scope,
                            "approval": approval_body,
                        },
                    )
            cargo_ids_by_order = self._loaded_order_cargo_ids(task)
            quantities = {
                order_id: len(cargo_ids) for order_id, cargo_ids in cargo_ids_by_order.items()
            }
            snapshots = self.session.pool.apply_dispatch_quantities(
                quantities,
                self.session.day,
                loaded_cargo_ids=cargo_ids_by_order,
            )
            if sum(int(row.get("quantity") or 0) for row in snapshots) != sum(quantities.values()):
                raise RuntimeError("dispatch_cargo_commit_mismatch")
            actual_vehicle_ids = tuple(
                sorted({event.vehicle_id for event in self._dispatch_events(task)})
            )
            actual_vehicle_type_ids = self._dispatched_vehicle_type_ids(task)
            self.session.engine._consume_vehicles(
                {
                    "vehicle_ids": list(actual_vehicle_type_ids),
                }
            )
            dispatch_id = f"SIM-{task_id}"
            self.session.dispatches.append(
                {
                    "dispatch_id": dispatch_id,
                    "day": int(self.session.day),
                    "dispatch_hour": float(self.session.hour),
                    "forced": False,
                    "dispatch_reason": "SIMULATION_APPROVED",
                    "execution_scope": "SIMULATION",
                    "status": "SIMULATED_DISPATCH",
                    "complete": False,
                    "review_required": False,
                    "partial": len(task["loaded_cargo_ids"]) < len(task["candidate"].placements),
                    "vehicle_ids": list(actual_vehicle_type_ids),
                    "vehicle_instance_ids": list(actual_vehicle_ids),
                    "requested_vehicle_ids": list(task["candidate"].vehicle_type_ids),
                    "order_ids": sorted(quantities),
                    "order_count": len(snapshots),
                    "piece_count": sum(quantities.values()),
                    "selected_piece_count": task["candidate"].selected_piece_count,
                    "unplaced_piece_count": max(
                        0,
                        task["candidate"].selected_piece_count - sum(quantities.values()),
                    ),
                    "orders_snapshot": deepcopy(snapshots),
                    "revenue": None,
                    "cost": None,
                    "backhaul_revenue": None,
                    "benefit": None,
                    "volume_utilization": None,
                    "weight_utilization": None,
                    "density_gap": None,
                    "deep_check": {},
                    "safety_verified": True,
                }
            )
            task["status"] = "SIMULATED_DISPATCH"
            task["approval"] = {
                **approval_body,
                "actor": actor,
                "execution_scope": scope,
            }
            decision_id = task.get("decision_id")
            if decision_id is not None:
                action = next(
                    row for row in self._decision_ledger.actions if row.decision_id == decision_id
                )
                snapshot = next(
                    row
                    for row in self._decision_ledger.snapshots
                    if row.snapshot_sha256 == action.snapshot_sha256
                )
                actual_order_ids, actual_vehicle_ids, actual_departure_at = (
                    self._actual_dispatch_facts(task, snapshot)
                )
                recorded_at = max(self._last_event_at, action.decided_at)
                outcome_key = canonical_sha256(
                    {
                        "decision_id": action.decision_id,
                        "action_sha256": action.action_sha256,
                        "task_id": task_id,
                        "actual_departure_at": actual_departure_at.isoformat(),
                    }
                )
                outcome = create_decision_outcome(
                    action,
                    outcome_id=f"OUT-{outcome_key[:16]}",
                    actual_result_status="VERIFIED_EXECUTED",
                    recorded_at=recorded_at,
                    actual_departure_at=actual_departure_at,
                    actual_vehicle_ids=actual_vehicle_ids,
                    actual_order_ids=actual_order_ids,
                    actual_total_cost=MoneyAmount.missing(),
                    manual_adjustment_count=len(task["manual_adjustments"]),
                )
                self._decision_ledger = self._decision_ledger.append_outcome(outcome)
            self.scenario_version += 1
            return self._remember(
                idempotency_key,
                command,
                {
                    "status": "SIMULATED_DISPATCH",
                    "task_id": task_id,
                    "dispatch_id": dispatch_id,
                    "vehicle_instance_ids": list(actual_vehicle_ids),
                    "loaded_cargo_ids": sorted(task["loaded_cargo_ids"]),
                    "scenario_version": self.scenario_version,
                    "execution_scope": "SIMULATION",
                    "external_writeback_count": 0,
                },
            )
        except Exception:
            self._rollback_unpersisted()
            raise

    def audit_export(self) -> dict[str, Any]:
        state = self.export_state()
        events = []
        persistence_status = "MEMORY_ONLY"
        if self.repository is not None:
            current = self.repository.get_simulation_state(self.scenario_id)
            events = self.repository.list_simulation_events(self.scenario_id)
            if current["state"] != state:
                raise RuntimeError("simulation_memory_projection_mismatch")
            persistence_status = "PERSISTED"
        return {
            "contract_version": SIMULATION_STATE_VERSION,
            "scenario_id": self.scenario_id,
            "scenario_version": self.scenario_version,
            "storage_revision": self._storage_revision,
            "persistence_status": persistence_status,
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
            "state": state,
            "events": events,
        }

    def _fact_package(self, *, include_dispatch_decision: bool) -> dict[str, Any]:
        simulation = self.snapshot()
        session = self.session.snapshot()
        timeline = []
        for index, event in enumerate(session.get("decision_log") or []):
            timeline.append(
                {
                    "source": "SESSION_DECISION_LOG",
                    "sequence": index + 1,
                    "event_type": str(event.get("event") or ""),
                    "sim_day": int(event.get("day") or self.session.day),
                    "sim_hour": float(event.get("hour") or 0.0),
                    "task_id": None,
                    "vehicle_id": None,
                    "cargo_id": event.get("cargo_id") or event.get("order_id"),
                    "payload": deepcopy(dict(event)),
                }
            )
        for task in simulation.get("tasks") or []:
            for vehicle_id, state in sorted((task.get("load_states") or {}).items()):
                raw_task = self._tasks[str(task["task_id"])]
                for event in raw_task["events"].get(vehicle_id, []):
                    occurred = event.occurred_at.astimezone(timezone(timedelta(hours=8)))
                    timeline.append(
                        {
                            "source": "LOAD_EVENT_CHAIN",
                            "sequence": int(event.sequence),
                            "event_type": event.event_type.value,
                            "sim_day": (occurred.date() - datetime(2026, 1, 1).date()).days + 1,
                            "sim_hour": occurred.hour + occurred.minute / 60.0,
                            "task_id": task["task_id"],
                            "vehicle_id": vehicle_id,
                            "cargo_id": event.payload.get("cargo_id"),
                            "payload": deepcopy(event.payload),
                            "event_sha256": event.event_sha256,
                        }
                    )
        timeline.sort(
            key=lambda row: (
                int(row["sim_day"]),
                float(row["sim_hour"]),
                str(row.get("source") or ""),
                str(row.get("task_id") or ""),
                str(row.get("vehicle_id") or ""),
                int(row.get("sequence") or 0),
            )
        )
        body = {
            "contract_version": "warehouse-simulation-fact-package-v1",
            "scenario_id": self.scenario_id or "MEMORY_ONLY",
            "simulated_at": self._simulation_datetime().isoformat(),
            "execution_scope": "SIMULATION",
            "evidence_label": "NON_ENTERPRISE_FIXTURE",
            "external_writeback_count": 0,
            "session": session,
            "simulation": simulation,
            "timeline": timeline,
        }
        if self._rolling_dispatch_config.enabled and include_dispatch_decision:
            current_advice = self.current_dispatch_advice()
            body["dispatch_decision"] = {
                "current_advice": (None if current_advice is None else current_advice.to_dict()),
                "ledger": self._decision_ledger.to_dict(),
            }
        return {**body, "fact_package_sha256": canonical_sha256(body)}

    def fact_package(self) -> dict[str, Any]:
        """Return the single immutable source for 3D, logs, replay and reports."""
        return self._fact_package(include_dispatch_decision=True)

    def loading_task_snapshots(self) -> list[dict[str, Any]]:
        """Project detached loading tasks without hashing unrelated session state."""
        tasks = []
        for task_id, task in sorted(self._tasks.items()):
            load_states = {
                vehicle_id: replay_load_events(events, vehicle_id=vehicle_id).to_dict()
                for vehicle_id, events in task["events"].items()
            }
            projected = {
                "task_id": task_id,
                "proposal_set_id": task["proposal_set_id"],
                "candidate": task["candidate"].to_dict(),
                "status": task["status"],
                "loaded_cargo_ids": sorted(task["loaded_cargo_ids"]),
                "manual_placements": deepcopy(task.get("manual_placements") or []),
                "manual_adjustments": deepcopy(task.get("manual_adjustments") or []),
                "review": deepcopy(task["review"]),
                "approval": deepcopy(task["approval"]),
                "decision_package": deepcopy(task.get("decision_package")),
                "decision_package_sha256": task.get("decision_package_sha256"),
                "decision_package_status": str(task.get("decision_package_status") or "NOT_BOUND"),
                "decision_package_error": task.get("decision_package_error"),
                "load_states": load_states,
            }
            if task.get("audit_context") is not None:
                projected["audit_context"] = deepcopy(task["audit_context"])
            if task.get("decision_id") is not None:
                projected["decision_id"] = task["decision_id"]
                projected["action_sha256"] = task["action_sha256"]
                if task.get("advice_sha256") is not None:
                    projected["advice_sha256"] = task["advice_sha256"]
            tasks.append(projected)
        return tasks

    def loading_task_evidence(self, task_id: str) -> dict[str, Any]:
        """Return detached evidence for one task without exporting session state."""
        task_key = str(task_id or "").strip()
        task = self._tasks.get(task_key)
        if task is None:
            raise KeyError("loading_task_not_found")
        evidence = self._task_to_state(task)
        evidence["last_event_at"] = self._last_event_at.isoformat()
        return deepcopy(evidence)

    def loading_task_operation_evidence(self, task_id: str) -> dict[str, Any]:
        """Return only the detached evidence needed for operation-fact capture."""
        task_key = str(task_id or "").strip()
        task = self._tasks.get(task_key)
        if task is None:
            raise KeyError("loading_task_not_found")
        candidate = task["candidate"]
        return {
            "task_id": task["task_id"],
            "candidate": {"placements": [deepcopy(row) for row in candidate.placements]},
            "review": deepcopy(task["review"]),
            "decision_package_sha256": task.get("decision_package_sha256"),
            "post_check": deepcopy((task.get("decision_package") or {}).get("post_check")),
            "events": {
                vehicle_id: [deepcopy(event.to_dict()) for event in events]
                for vehicle_id, events in sorted(task["events"].items())
            },
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "scenario_version": self.scenario_version,
            "state_sha256": simulation_state_sha256(
                self.session,
                reservations=self.reservations(),
            ),
            "reservations": self.reservations(),
            "tasks": self.loading_task_snapshots(),
        }


__all__ = [
    "SimulationCoordinator",
    "validate_automatic_economic_override_rule_evidence",
]
