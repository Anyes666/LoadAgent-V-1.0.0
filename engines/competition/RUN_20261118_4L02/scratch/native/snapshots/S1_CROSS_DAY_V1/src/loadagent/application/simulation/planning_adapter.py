"""Pure proposal adapter over the existing dynamic dispatch engine."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any, Callable, Mapping, Sequence

from src.loadagent.application.dispatch.capacity_revenue_optimizer import (
    CapacityAllocation,
    CapacityVehicleAssignment,
)
from src.loadagent.application.dispatch.contracts import (
    CurrentAllocationValidation,
    WHOLE_ORDER_POLICY,
)

from src.loadagent.domain.operational_contracts import canonical_sha256


V1_SIMULATION_PROPOSAL_VERSION = "loadagent-simulation-proposal-v1"
SIMULATION_PROPOSAL_VERSION = "loadagent-simulation-proposal-v2"
EVIDENCE_SIMULATION_PROPOSAL_VERSION = "loadagent-simulation-proposal-v3"


def _sorted_mapping(value: Mapping[str, int] | None) -> dict[str, int]:
    return {
        str(key): int(amount)
        for key, amount in sorted(dict(value or {}).items())
        if int(amount) > 0
    }


def _reservation_body(reservations: Mapping[str, Any] | None) -> dict[str, Any]:
    value = dict(reservations or {})
    raw_cargo_ids = value.get("cargo_ids") or ()
    if isinstance(raw_cargo_ids, (str, bytes)):
        raise ValueError("simulation_reservation_cargo_ids_invalid")
    return {
        "order_quantities": _sorted_mapping(value.get("order_quantities")),
        "vehicle_counts": _sorted_mapping(value.get("vehicle_counts")),
        "cargo_ids": sorted({str(cargo_id) for cargo_id in raw_cargo_ids if str(cargo_id)}),
    }


def simulation_state_sha256(session, *, reservations: Mapping[str, Any] | None = None) -> str:
    """Hash candidate-relevant state while excluding UI-only session data."""
    current_time = (int(session.day), float(session.hour))
    arrived_pending_order_ids = sorted(
        str(order_id)
        for order_id, order in session.pool.orders.items()
        if order.get("dispatched_day") is None
        and (
            int(order.get("arrival_day") or 1),
            float(order.get("arrival_hour") or 0.0),
        )
        <= current_time
    )
    body = {
        "day": int(session.day),
        "arrived_pending_order_ids": arrived_pending_order_ids,
        "orders": [
            deepcopy(row)
            for _, row in sorted(
                session.pool.orders.items(),
                key=lambda item: str(item[0]),
            )
        ],
        "vehicle_availability": _sorted_mapping(session.engine.vehicle_availability),
        "dispatches": deepcopy(session.dispatches),
        "reservations": _reservation_body(reservations),
    }
    return canonical_sha256(body)


def _safe_subset_allocation(snapshot, allocation, candidate) -> CapacityAllocation:
    orders = {str(row["order_id"]): row for row in snapshot.active_orders}
    cargo_to_order = {
        str(cargo_id): order_id
        for order_id, order in orders.items()
        for cargo_id in order.get("cargo_ids") or ()
    }
    by_vehicle: dict[str, dict[str, int]] = {}
    for placement in candidate.placements:
        vehicle_id = str(placement.get("vehicle_id") or "")
        cargo_id = str(placement.get("cargo_id") or "")
        order_id = cargo_to_order.get(cargo_id)
        if not vehicle_id or order_id is None:
            raise ValueError("simulation_safe_subset_identity_incomplete")
        quantities = by_vehicle.setdefault(vehicle_id, {})
        quantities[order_id] = quantities.get(order_id, 0) + 1
    if set(by_vehicle) != set(allocation.vehicle_instance_ids):
        raise ValueError("simulation_safe_subset_vehicle_coverage_incomplete")
    loaded = tuple(sorted(candidate.loaded_quantities))
    combined: dict[str, int] = {}
    for quantities in by_vehicle.values():
        for order_id, quantity in quantities.items():
            combined[order_id] = combined.get(order_id, 0) + quantity
    if tuple(sorted(combined.items())) != loaded:
        raise ValueError("simulation_safe_subset_quantity_mismatch")
    type_by_instance = dict(
        zip(allocation.vehicle_instance_ids, allocation.vehicle_type_ids, strict=True)
    )
    assignments = []
    for vehicle_id in sorted(by_vehicle):
        quantities = tuple(sorted(by_vehicle[vehicle_id].items()))
        assignments.append(
            CapacityVehicleAssignment(
                vehicle_instance_id=vehicle_id,
                vehicle_type_id=type_by_instance[vehicle_id],
                current_order_quantities=quantities,
                forecast_bucket_quantities=(),
                used_volume_m3=round(
                    sum(
                        float(orders[order_id]["unit_volume_m3"]) * quantity
                        for order_id, quantity in quantities
                    ),
                    2,
                ),
                used_weight_kg=round(
                    sum(
                        float(orders[order_id]["unit_weight_kg"]) * quantity
                        for order_id, quantity in quantities
                    ),
                    1,
                ),
            )
        )
    revenue = round(
        sum(
            orders[order_id]["unit_revenue"].arithmetic_value() * quantity
            for order_id, quantity in loaded
        ),
        2,
    )
    order_cost = round(
        sum(
            orders[order_id]["unit_attributable_cost"].arithmetic_value() * quantity
            for order_id, quantity in loaded
        ),
        2,
    )
    total_volume = round(sum(row.used_volume_m3 for row in assignments), 2)
    total_weight = round(sum(row.used_weight_kg for row in assignments), 1)
    signature = {
        "source_allocation_sha256": allocation.allocation_sha256,
        "current_order_quantities": [list(row) for row in loaded],
        "vehicle_instance_ids": sorted(by_vehicle),
    }
    body_values = dict(
        allocation_id=f"CAP-3D-{canonical_sha256(signature)[:16]}",
        current_order_quantities=loaded,
        forecast_bucket_quantities=(),
        vehicle_assignments=tuple(assignments),
        vehicle_instance_ids=tuple(sorted(by_vehicle)),
        vehicle_type_ids=tuple(type_by_instance[value] for value in sorted(by_vehicle)),
        total_cargo_piece_count=sum(combined.values()),
        total_volume_m3=total_volume,
        total_weight_kg=total_weight,
        revenue_yuan=revenue,
        attributable_order_cost_yuan=order_cost,
        vehicle_cost_yuan=allocation.vehicle_cost_yuan,
        contribution_profit_yuan=round(
            revenue
            + allocation.backhaul_expected_revenue_yuan
            - order_cost
            - allocation.vehicle_cost_yuan
            - allocation.incremental_return_cost_yuan,
            2,
        ),
        vehicle_count=len(assignments),
        state_change_count=allocation.state_change_count,
        feasibility_scope=allocation.feasibility_scope,
        allocation_sha256="",
        backhaul_expected_revenue_yuan=allocation.backhaul_expected_revenue_yuan,
        incremental_return_cost_yuan=allocation.incremental_return_cost_yuan,
    )
    adjusted = CapacityAllocation(**body_values)
    return CapacityAllocation(
        **{**body_values, "allocation_sha256": canonical_sha256(adjusted.body())}
    )


@dataclass(frozen=True)
class CandidateProposal:
    candidate_id: str
    candidate_sha256: str
    status: str
    order_ids: tuple[str, ...]
    vehicle_instance_ids: tuple[str, ...]
    vehicle_type_ids: tuple[str, ...]
    loaded_quantities: tuple[tuple[str, int], ...]
    placements: tuple[dict[str, Any], ...]
    selected_piece_count: int
    loaded_piece_count: int
    capacity_volume_m3: float
    volume_utilization: float
    weight_utilization: float
    benefit_yuan: float | None
    gate_reason: str | None
    post_check: tuple[dict[str, Any], ...] = ()
    planner_result_sha256: str | None = None
    contract_version: str = SIMULATION_PROPOSAL_VERSION
    planner_evidence: dict[str, Any] | None = None

    @classmethod
    def create(
        cls,
        *,
        status: str,
        order_ids: Sequence[str],
        vehicle_instance_ids: Sequence[str],
        vehicle_type_ids: Sequence[str],
        loaded_quantities: Mapping[str, int],
        placements: Sequence[Mapping[str, Any]],
        selected_piece_count: int,
        loaded_piece_count: int,
        capacity_volume_m3: float,
        volume_utilization: float,
        weight_utilization: float,
        benefit_yuan: float | None,
        gate_reason: str | None,
        post_check: Sequence[Mapping[str, Any]] = (),
        planner_result_sha256: str | None = None,
        planner_evidence: Mapping[str, Any] | None = None,
    ) -> "CandidateProposal":
        normalized_instance_ids = tuple(str(value or "").strip() for value in vehicle_instance_ids)
        normalized_type_ids = tuple(str(value or "").strip() for value in vehicle_type_ids)
        if not normalized_instance_ids or any(not value for value in normalized_instance_ids):
            raise ValueError("simulation_vehicle_instance_ids_required")
        if len(set(normalized_instance_ids)) != len(normalized_instance_ids):
            raise ValueError("simulation_vehicle_instance_ids_duplicate")
        if len(normalized_instance_ids) != len(normalized_type_ids):
            raise ValueError("simulation_vehicle_identity_count_mismatch")
        normalized_placements = [deepcopy(dict(value)) for value in placements]
        placement_vehicle_ids = {
            str(value.get("vehicle_id") or "").strip() for value in normalized_placements
        }
        if not placement_vehicle_ids <= set(normalized_instance_ids):
            raise ValueError("simulation_placement_vehicle_instance_unknown")
        evidence = None if planner_evidence is None else deepcopy(dict(planner_evidence))
        if evidence is not None:
            if (
                set(evidence)
                != {"contract_version", "status", "elapsed", "metrics", "candidate_audit"}
                or evidence["contract_version"] != "loadagent-source-planner-evidence-v1"
                or not isinstance(evidence["status"], str)
                or not isinstance(evidence["metrics"], Mapping)
                or not isinstance(evidence["candidate_audit"], (Mapping, list))
                or (
                    evidence["elapsed"] is not None
                    and (
                        isinstance(evidence["elapsed"], bool)
                        or not isinstance(evidence["elapsed"], (int, float))
                        or evidence["elapsed"] < 0
                        or not math.isfinite(evidence["elapsed"])
                    )
                )
            ):
                raise ValueError("simulation_planner_evidence_invalid")
        version = (
            EVIDENCE_SIMULATION_PROPOSAL_VERSION
            if evidence is not None
            else SIMULATION_PROPOSAL_VERSION
        )
        core = {
            "contract_version": version,
            "status": str(status),
            "order_ids": sorted(str(value) for value in order_ids),
            "vehicle_instance_ids": list(normalized_instance_ids),
            "vehicle_type_ids": list(normalized_type_ids),
            "loaded_quantities": _sorted_mapping(loaded_quantities),
            "placements": normalized_placements,
            "selected_piece_count": int(selected_piece_count),
            "loaded_piece_count": int(loaded_piece_count),
            "capacity_volume_m3": float(capacity_volume_m3),
            "volume_utilization": float(volume_utilization),
            "weight_utilization": float(weight_utilization),
            "benefit_yuan": None if benefit_yuan is None else float(benefit_yuan),
            "gate_reason": str(gate_reason) if gate_reason else None,
        }
        checks = [deepcopy(dict(value)) for value in post_check]
        planner_hash = (
            None if planner_result_sha256 is None else str(planner_result_sha256).strip().upper()
        )
        if planner_hash is not None and (
            len(planner_hash) != 64 or any(char not in "0123456789ABCDEF" for char in planner_hash)
        ):
            raise ValueError("simulation_planner_result_hash_invalid")
        if checks or planner_hash is not None:
            core["post_check"] = checks
            core["planner_result_sha256"] = planner_hash
        if evidence is not None:
            if planner_hash is None:
                raise ValueError("simulation_planner_evidence_hash_required")
            core["planner_evidence"] = evidence
        signature = canonical_sha256(core)
        candidate_id = f"CAND-{signature[:16]}"
        body = {**core, "candidate_id": candidate_id}
        return cls(
            candidate_id=candidate_id,
            candidate_sha256=canonical_sha256(body),
            status=core["status"],
            order_ids=tuple(core["order_ids"]),
            vehicle_instance_ids=tuple(core["vehicle_instance_ids"]),
            vehicle_type_ids=tuple(core["vehicle_type_ids"]),
            loaded_quantities=tuple(core["loaded_quantities"].items()),
            placements=tuple(deepcopy(core["placements"])),
            selected_piece_count=core["selected_piece_count"],
            loaded_piece_count=core["loaded_piece_count"],
            capacity_volume_m3=core["capacity_volume_m3"],
            volume_utilization=core["volume_utilization"],
            weight_utilization=core["weight_utilization"],
            benefit_yuan=core["benefit_yuan"],
            gate_reason=core["gate_reason"],
            post_check=tuple(checks),
            planner_result_sha256=planner_hash,
            contract_version=version,
            planner_evidence=evidence,
        )

    @property
    def loaded_quantities_dict(self) -> dict[str, int]:
        return dict(self.loaded_quantities)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "CandidateProposal":
        version = value.get("contract_version")
        if version == V1_SIMULATION_PROPOSAL_VERSION:
            return cls._from_v1_dict(value)
        if version not in {SIMULATION_PROPOSAL_VERSION, EVIDENCE_SIMULATION_PROPOSAL_VERSION}:
            raise ValueError("simulation_candidate_contract_version_invalid")
        candidate = cls.create(
            status=str(value.get("status") or ""),
            order_ids=value.get("order_ids") or (),
            vehicle_instance_ids=value.get("vehicle_instance_ids") or (),
            vehicle_type_ids=value.get("vehicle_type_ids") or (),
            loaded_quantities=value.get("loaded_quantities") or {},
            placements=value.get("placements") or (),
            selected_piece_count=int(value.get("selected_piece_count") or 0),
            loaded_piece_count=int(value.get("loaded_piece_count") or 0),
            capacity_volume_m3=float(value.get("capacity_volume_m3") or 0.0),
            volume_utilization=float(value.get("volume_utilization") or 0.0),
            weight_utilization=float(value.get("weight_utilization") or 0.0),
            benefit_yuan=value.get("benefit_yuan"),
            gate_reason=value.get("gate_reason"),
            post_check=value.get("post_check") or (),
            planner_result_sha256=value.get("planner_result_sha256"),
            planner_evidence=value.get("planner_evidence"),
        )
        if str(value.get("candidate_id") or "") != candidate.candidate_id:
            raise ValueError("simulation_candidate_id_mismatch")
        if str(value.get("candidate_sha256") or "") != candidate.candidate_sha256:
            raise ValueError("simulation_candidate_hash_mismatch")
        if candidate.to_dict() != dict(value):
            raise ValueError("simulation_candidate_contract_mismatch")
        return candidate

    @classmethod
    def _from_v1_dict(cls, value: Mapping[str, Any]) -> "CandidateProposal":
        core = {
            "contract_version": V1_SIMULATION_PROPOSAL_VERSION,
            "status": str(value.get("status") or ""),
            "order_ids": sorted(str(item) for item in value.get("order_ids") or ()),
            "vehicle_type_ids": [str(item) for item in value.get("vehicle_type_ids") or ()],
            "loaded_quantities": _sorted_mapping(value.get("loaded_quantities")),
            "placements": [deepcopy(dict(item)) for item in value.get("placements") or ()],
            "selected_piece_count": int(value.get("selected_piece_count") or 0),
            "loaded_piece_count": int(value.get("loaded_piece_count") or 0),
            "capacity_volume_m3": float(value.get("capacity_volume_m3") or 0.0),
            "volume_utilization": float(value.get("volume_utilization") or 0.0),
            "weight_utilization": float(value.get("weight_utilization") or 0.0),
            "benefit_yuan": (
                None if value.get("benefit_yuan") is None else float(value["benefit_yuan"])
            ),
            "gate_reason": str(value["gate_reason"]) if value.get("gate_reason") else None,
        }
        checks = [deepcopy(dict(item)) for item in value.get("post_check") or ()]
        planner_hash = value.get("planner_result_sha256")
        if planner_hash is not None:
            planner_hash = str(planner_hash).strip().upper()
            if len(planner_hash) != 64 or any(
                char not in "0123456789ABCDEF" for char in planner_hash
            ):
                raise ValueError("simulation_planner_result_hash_invalid")
        if checks or planner_hash is not None:
            core["post_check"] = checks
            core["planner_result_sha256"] = planner_hash
        signature = canonical_sha256(core)
        candidate_id = f"CAND-{signature[:16]}"
        body = {**core, "candidate_id": candidate_id}
        candidate = cls(
            candidate_id=candidate_id,
            candidate_sha256=canonical_sha256(body),
            status=core["status"],
            order_ids=tuple(core["order_ids"]),
            vehicle_instance_ids=(),
            vehicle_type_ids=tuple(core["vehicle_type_ids"]),
            loaded_quantities=tuple(core["loaded_quantities"].items()),
            placements=tuple(deepcopy(core["placements"])),
            selected_piece_count=core["selected_piece_count"],
            loaded_piece_count=core["loaded_piece_count"],
            capacity_volume_m3=core["capacity_volume_m3"],
            volume_utilization=core["volume_utilization"],
            weight_utilization=core["weight_utilization"],
            benefit_yuan=core["benefit_yuan"],
            gate_reason=core["gate_reason"],
            post_check=tuple(checks),
            planner_result_sha256=planner_hash,
            contract_version=V1_SIMULATION_PROPOSAL_VERSION,
        )
        if str(value.get("candidate_id") or "") != candidate.candidate_id:
            raise ValueError("simulation_candidate_id_mismatch")
        if str(value.get("candidate_sha256") or "") != candidate.candidate_sha256:
            raise ValueError("simulation_candidate_hash_mismatch")
        if candidate.to_dict() != dict(value):
            raise ValueError("simulation_candidate_contract_mismatch")
        return candidate

    def to_dict(self) -> dict[str, Any]:
        result = {
            "contract_version": self.contract_version,
            "candidate_id": self.candidate_id,
            "candidate_sha256": self.candidate_sha256,
            "status": self.status,
            "order_ids": list(self.order_ids),
            "vehicle_type_ids": list(self.vehicle_type_ids),
            "loaded_quantities": self.loaded_quantities_dict,
            "placements": deepcopy(list(self.placements)),
            "selected_piece_count": self.selected_piece_count,
            "loaded_piece_count": self.loaded_piece_count,
            "capacity_volume_m3": self.capacity_volume_m3,
            "volume_utilization": self.volume_utilization,
            "weight_utilization": self.weight_utilization,
            "benefit_yuan": self.benefit_yuan,
            "gate_reason": self.gate_reason,
        }
        if self.contract_version in {
            SIMULATION_PROPOSAL_VERSION,
            EVIDENCE_SIMULATION_PROPOSAL_VERSION,
        }:
            result["vehicle_instance_ids"] = list(self.vehicle_instance_ids)
        if self.post_check or self.planner_result_sha256 is not None:
            result["post_check"] = deepcopy(list(self.post_check))
            result["planner_result_sha256"] = self.planner_result_sha256
        if self.planner_evidence is not None:
            result["planner_evidence"] = deepcopy(self.planner_evidence)
        return result


@dataclass(frozen=True)
class ProposalSet:
    proposal_set_id: str
    selection_sha256: str
    source_state_sha256: str
    policy_version: str
    generated_at: str
    candidates: tuple[CandidateProposal, ...]
    contract_version: str = SIMULATION_PROPOSAL_VERSION

    @classmethod
    def create(
        cls,
        *,
        source_state_sha256: str,
        policy_version: str,
        candidates: Sequence[CandidateProposal],
        generated_at: str | None = None,
    ) -> "ProposalSet":
        generated_at = generated_at or datetime.now(timezone.utc).isoformat()
        if any(
            candidate.contract_version
            not in {SIMULATION_PROPOSAL_VERSION, EVIDENCE_SIMULATION_PROPOSAL_VERSION}
            for candidate in candidates
        ):
            raise ValueError("simulation_proposal_candidate_version_mismatch")
        version = (
            EVIDENCE_SIMULATION_PROPOSAL_VERSION
            if any(
                candidate.contract_version == EVIDENCE_SIMULATION_PROPOSAL_VERSION
                for candidate in candidates
            )
            else SIMULATION_PROPOSAL_VERSION
        )
        body = {
            "contract_version": version,
            "source_state_sha256": str(source_state_sha256),
            "policy_version": str(policy_version),
            "generated_at": generated_at,
            "candidates": [candidate.to_dict() for candidate in candidates],
        }
        selection_sha256 = canonical_sha256(body)
        return cls(
            proposal_set_id=f"PROP-{selection_sha256[:16]}",
            selection_sha256=selection_sha256,
            source_state_sha256=str(source_state_sha256),
            policy_version=str(policy_version),
            generated_at=generated_at,
            candidates=tuple(candidates),
            contract_version=version,
        )

    def candidate(self, candidate_id: str) -> CandidateProposal | None:
        return next(
            (item for item in self.candidates if item.candidate_id == candidate_id),
            None,
        )

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ProposalSet":
        version = value.get("contract_version")
        if version not in {
            V1_SIMULATION_PROPOSAL_VERSION,
            SIMULATION_PROPOSAL_VERSION,
            EVIDENCE_SIMULATION_PROPOSAL_VERSION,
        }:
            raise ValueError("simulation_proposal_contract_version_invalid")
        candidates = tuple(
            CandidateProposal.from_dict(item) for item in value.get("candidates") or ()
        )
        allowed = (
            {SIMULATION_PROPOSAL_VERSION, EVIDENCE_SIMULATION_PROPOSAL_VERSION}
            if version == EVIDENCE_SIMULATION_PROPOSAL_VERSION
            else {version}
        )
        if any(candidate.contract_version not in allowed for candidate in candidates):
            raise ValueError("simulation_proposal_candidate_version_mismatch")
        body = {
            "contract_version": version,
            "source_state_sha256": str(value.get("source_state_sha256") or ""),
            "policy_version": str(value.get("policy_version") or ""),
            "generated_at": str(value.get("generated_at") or ""),
            "candidates": [candidate.to_dict() for candidate in candidates],
        }
        selection_sha256 = canonical_sha256(body)
        if str(value.get("selection_sha256") or "") != selection_sha256:
            raise ValueError("simulation_proposal_hash_mismatch")
        proposal_set_id = f"PROP-{selection_sha256[:16]}"
        if str(value.get("proposal_set_id") or "") != proposal_set_id:
            raise ValueError("simulation_proposal_id_mismatch")
        result = cls(
            proposal_set_id=proposal_set_id,
            selection_sha256=selection_sha256,
            source_state_sha256=body["source_state_sha256"],
            policy_version=body["policy_version"],
            generated_at=body["generated_at"],
            candidates=candidates,
            contract_version=str(version),
        )
        if result.to_dict() != dict(value):
            raise ValueError("simulation_proposal_contract_mismatch")
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "proposal_set_id": self.proposal_set_id,
            "selection_sha256": self.selection_sha256,
            "source_state_sha256": self.source_state_sha256,
            "policy_version": self.policy_version,
            "generated_at": self.generated_at,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
        }


def _apply_reservations(clone, reservations: Mapping[str, Any] | None) -> None:
    body = _reservation_body(reservations)
    explicit_by_order: dict[str, list[str]] = {}
    order_ids = sorted(clone.pool.orders, key=len, reverse=True)
    explicit_owners: dict[str, str] = {}
    for order_id in order_ids:
        for cargo_id in clone.pool.orders[order_id].get("cargo_ids") or ():
            cargo_id = str(cargo_id)
            if cargo_id in explicit_owners:
                raise ValueError("simulation_reservation_cargo_id_ambiguous")
            explicit_owners[cargo_id] = order_id
    for cargo_id in body["cargo_ids"]:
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
            raise ValueError("simulation_reservation_cargo_id_unknown")
        explicit_by_order.setdefault(order_id, []).append(cargo_id)
    for order_id, quantity in body["order_quantities"].items():
        order = clone.pool.orders.get(order_id)
        if order is None:
            continue
        original_quantity = int(order.get("quantity") or 0)
        explicit_ids = explicit_by_order.pop(order_id, [])
        if len(explicit_ids) > quantity:
            raise ValueError("simulation_reservation_cargo_quantity_mismatch")
        remaining = max(0, original_quantity - quantity)
        if remaining:
            order["quantity"] = remaining
            if explicit_ids:
                all_cargo_ids = list(
                    order.get("cargo_ids")
                    or (f"{order_id}-{index}" for index in range(1, original_quantity + 1))
                )
                if not set(explicit_ids) <= set(all_cargo_ids):
                    raise ValueError("simulation_reservation_cargo_id_unknown")
                available_ids = [
                    cargo_id for cargo_id in all_cargo_ids if cargo_id not in explicit_ids
                ]
                count_only = quantity - len(explicit_ids)
                order["cargo_ids"] = available_ids[count_only:]
                if len(order["cargo_ids"]) != remaining:
                    raise ValueError("simulation_reservation_cargo_quantity_mismatch")
        else:
            clone.pool.orders.pop(order_id, None)
    if explicit_by_order:
        raise ValueError("simulation_reservation_cargo_quantity_mismatch")
    availability = clone.engine.vehicle_availability
    if availability is not None:
        for vehicle_type_id, count in body["vehicle_counts"].items():
            availability[vehicle_type_id] = max(
                0,
                int(availability.get(vehicle_type_id, 0)) - count,
            )
        clone.engine._refresh_options()


def _placement_records(candidate: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    deep = candidate.get("deep_check") or {}
    records = []
    for row in deep.get("result_records") or []:
        value = dict(row)
        records.append(
            {
                "cargo_id": str(value.get("cargo_id") or ""),
                "vehicle_id": str(value.get("vehicle_id") or ""),
                "placement": {
                    "resolution": "EXACT",
                    "x_cm": float(value.get("x") or 0.0),
                    "y_cm": float(value.get("y") or 0.0),
                    "z_cm": float(value.get("z") or 0.0),
                    "orientation": value.get("orientation", 0),
                },
                "dim_x_cm": float(value.get("dim_x") or 0.0),
                "dim_y_cm": float(value.get("dim_y") or 0.0),
                "dim_z_cm": float(value.get("dim_z") or 0.0),
                "load_seq": int(value.get("load_seq") or len(records) + 1),
                "handling_method": "FORKLIFT",
            }
        )
    return tuple(records)


def _replace_vehicle_ids(value: Any, replacements: Mapping[str, str]) -> Any:
    if isinstance(value, str):
        return replacements.get(value, value)
    if isinstance(value, Mapping):
        return {
            key: deepcopy(item)
            if key == "planner_evidence"
            else _replace_vehicle_ids(item, replacements)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_replace_vehicle_ids(item, replacements) for item in value]
    if isinstance(value, tuple):
        return tuple(_replace_vehicle_ids(item, replacements) for item in value)
    return deepcopy(value)


def _generated_at(session) -> str:
    return (
        datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=8)))
        + timedelta(days=max(1, int(session.day)) - 1, hours=float(session.hour))
    ).isoformat()


def _candidate_proposal(
    engine,
    raw: Mapping[str, Any],
    *,
    include_planner_evidence: bool,
    vehicle_identity_pairs: Sequence[tuple[str, str]] | None = None,
) -> CandidateProposal:
    gate_ok, gate_reason = engine._passes_gate(raw)
    original_deep = raw.get("deep_check") or {}
    option = raw.get("option") or {}
    vehicle_type_ids = tuple(str(value) for value in option.get("vehicle_ids") or ())
    if vehicle_identity_pairs is not None:
        normalized_pairs = tuple(
            (str(instance_id or "").strip(), str(type_id or "").strip())
            for instance_id, type_id in vehicle_identity_pairs
        )
        instance_ids = tuple(instance_id for instance_id, _ in normalized_pairs)
        paired_type_ids = tuple(type_id for _, type_id in normalized_pairs)
        if not instance_ids or any(not value for value in instance_ids):
            raise ValueError("simulation_vehicle_instance_ids_required")
        if len(set(instance_ids)) != len(instance_ids):
            raise ValueError("simulation_vehicle_instance_ids_duplicate")
        if paired_type_ids != vehicle_type_ids:
            raise ValueError("simulation_planner_vehicle_types_mismatch")
        replacements = {
            f"{type_id}-{index}": instance_id
            for index, (instance_id, type_id) in enumerate(normalized_pairs, 1)
        }
        deep = _replace_vehicle_ids(original_deep, replacements)
        planner_vehicle_ids = instance_ids
    else:
        deep = deepcopy(original_deep)
        planner_vehicle_ids = tuple(str(value) for value in deep.get("selected_vehicle_ids") or ())
        if len(planner_vehicle_ids) != len(vehicle_type_ids):
            planner_vehicle_ids = tuple(
                f"{vehicle_type_id}-{index}"
                for index, vehicle_type_id in enumerate(vehicle_type_ids, 1)
            )
    placements = _placement_records({**raw, "deep_check": deep})
    loaded_quantities = raw.get("loaded_quantities") or {}
    loaded_piece_count = int(raw.get("loaded_piece_count") or 0)
    hard_failed = bool(raw.get("hard_safety_failed")) or deep.get("status") in {
        "blocked",
        "deep_check_failed",
    }
    proposed_subset_complete = (
        bool(placements)
        and len(placements) == loaded_piece_count
        and bool(raw.get("safety_verified"))
        and not raw.get("review_required")
    )
    safe_geometry = proposed_subset_complete and deep.get("status") != "capacity_only"
    center_repair = (deep.get("planner_metrics") or {}).get("center_of_gravity_repair") or {}
    center_repair_requires_review = center_repair.get("status") == "applied"
    loading_only_gate = gate_reason in {
        "actual_3d_utilization_below_gate",
        "planning_utilization_below_gate",
        "non_positive_benefit",
    }
    if hard_failed:
        status = "REJECTED_HARD_RULE"
    elif center_repair_requires_review:
        # A bounded translation is useful as a diagnostic/recovery artifact,
        # but it is not evidence that an automatic dispatch may bypass the
        # center-of-gravity review gate.
        status = "MANUAL_LOAD_REVIEW"
    elif safe_geometry and (raw.get("operator_confirmation_required") or loading_only_gate):
        status = "SAFE_FOR_OPERATOR_CONFIRMATION"
    elif not gate_ok or not safe_geometry or deep.get("status") == "capacity_only":
        status = "MANUAL_LOAD_REVIEW"
    else:
        status = "SAFE_FOR_CONFIRMATION"
    return CandidateProposal.create(
        status=status,
        order_ids=sorted(loaded_quantities),
        vehicle_instance_ids=planner_vehicle_ids,
        vehicle_type_ids=vehicle_type_ids,
        loaded_quantities=loaded_quantities,
        placements=placements,
        selected_piece_count=(
            loaded_piece_count
            if status
            in {
                "SAFE_FOR_CONFIRMATION",
                "SAFE_FOR_OPERATOR_CONFIRMATION",
            }
            else int(raw.get("selected_piece_count") or 0)
        ),
        loaded_piece_count=loaded_piece_count,
        capacity_volume_m3=float(option.get("total_volume_m3") or 0.0),
        volume_utilization=float(raw.get("volume_utilization") or 0.0),
        weight_utilization=float(raw.get("weight_utilization") or 0.0),
        benefit_yuan=float(raw.get("benefit") or 0.0),
        gate_reason=None if gate_ok else gate_reason,
        post_check=(deep.get("post_check") or ()) if include_planner_evidence else (),
        planner_result_sha256=(canonical_sha256(deep) if include_planner_evidence else None),
        planner_evidence=deep.get("planner_evidence") if include_planner_evidence else None,
    )


class SimulationPlanningAdapter:
    """Translate engine candidates into immutable simulation proposals."""

    policy_version = "warehouse-human-in-loop-v1"

    def __init__(
        self,
        *,
        vehicle_identity_provider: Callable[..., Sequence[tuple[str, str]]] | None = None,
    ) -> None:
        if vehicle_identity_provider is not None and not callable(vehicle_identity_provider):
            raise ValueError("simulation_vehicle_identity_provider_invalid")
        self.vehicle_identity_provider = vehicle_identity_provider

    @staticmethod
    def _identity_pairs_for_types(
        available_pairs: Sequence[tuple[str, str]],
        vehicle_type_ids: Sequence[str],
    ) -> tuple[tuple[str, str], ...]:
        by_type: dict[str, list[str]] = {}
        seen_instances: set[str] = set()
        for raw_pair in available_pairs:
            if not isinstance(raw_pair, (tuple, list)) or len(raw_pair) != 2:
                raise ValueError("simulation_vehicle_identity_pair_invalid")
            instance_id = str(raw_pair[0] or "").strip()
            type_id = str(raw_pair[1] or "").strip()
            if not instance_id or not type_id or instance_id in seen_instances:
                raise ValueError("simulation_vehicle_identity_pair_invalid")
            seen_instances.add(instance_id)
            by_type.setdefault(type_id, []).append(instance_id)
        resolved = []
        for raw_type_id in vehicle_type_ids:
            type_id = str(raw_type_id)
            instances = by_type.get(type_id) or []
            if not instances:
                raise ValueError("simulation_vehicle_instance_unavailable")
            resolved.append((instances.pop(0), type_id))
        return tuple(resolved)

    def propose(
        self,
        session,
        *,
        candidate_limit: int = 3,
        reservations: Mapping[str, Any] | None = None,
    ) -> ProposalSet:
        source_hash = simulation_state_sha256(session, reservations=reservations)
        clone = deepcopy(session)
        _apply_reservations(clone, reservations)
        raw_candidates = clone.engine.propose_candidates(
            clone.pool,
            clone.day,
            hour=clone.hour,
            require_trigger=False,
            limit=candidate_limit,
        )
        available_pairs = None
        if self.vehicle_identity_provider is not None:
            provided = self.vehicle_identity_provider(
                session,
                deepcopy(dict(reservations or {})),
            )
            if isinstance(provided, (str, bytes)):
                raise ValueError("simulation_vehicle_identity_pairs_required")
            available_pairs = tuple(provided)
        candidates = [
            _candidate_proposal(
                clone.engine,
                raw,
                include_planner_evidence=True,
                vehicle_identity_pairs=(
                    None
                    if available_pairs is None
                    else self._identity_pairs_for_types(
                        available_pairs,
                        tuple(
                            str(value)
                            for value in (raw.get("option") or {}).get("vehicle_ids") or ()
                        ),
                    )
                ),
            )
            for raw in raw_candidates
        ]
        after_hash = simulation_state_sha256(session, reservations=reservations)
        if after_hash != source_hash:
            raise RuntimeError("proposal_mutated_business_state")
        return ProposalSet.create(
            source_state_sha256=source_hash,
            policy_version=self.policy_version,
            candidates=candidates,
            generated_at=_generated_at(session),
        )

    def validate_allocation(
        self,
        session,
        *,
        order_quantities: Mapping[str, int],
        vehicle_instance_ids: Sequence[str],
        vehicle_type_ids: Sequence[str],
        reservations: Mapping[str, Any] | None = None,
    ) -> ProposalSet:
        """Validate one exact capacity allocation on an isolated session copy."""
        if isinstance(vehicle_instance_ids, (str, bytes)) or isinstance(
            vehicle_type_ids, (str, bytes)
        ):
            raise ValueError("simulation_vehicle_identity_sequences_required")
        normalized_instance_ids = tuple(vehicle_instance_ids)
        normalized_type_ids = tuple(vehicle_type_ids)
        if len(normalized_instance_ids) != len(normalized_type_ids):
            raise ValueError("simulation_vehicle_identity_count_mismatch")
        source_hash = simulation_state_sha256(session, reservations=reservations)
        clone = deepcopy(session)
        _apply_reservations(clone, reservations)
        raw = clone.engine.evaluate_allocation(
            clone.pool,
            clone.day,
            hour=clone.hour,
            order_quantities=order_quantities,
            vehicle_type_ids=normalized_type_ids,
        )
        candidate = _candidate_proposal(
            clone.engine,
            raw,
            include_planner_evidence=True,
            vehicle_identity_pairs=tuple(zip(normalized_instance_ids, normalized_type_ids)),
        )
        if simulation_state_sha256(session, reservations=reservations) != source_hash:
            raise RuntimeError("allocation_validation_mutated_business_state")
        return ProposalSet.create(
            source_state_sha256=source_hash,
            policy_version=self.policy_version,
            candidates=(candidate,),
            generated_at=_generated_at(session),
        )


class SimulationCurrentAllocationValidator:
    """Run one capacity allocation through the real simulation planner checks."""

    def __init__(
        self,
        session,
        *,
        planning_adapter: SimulationPlanningAdapter | None = None,
        reservations_provider=None,
    ) -> None:
        if reservations_provider is not None and not callable(reservations_provider):
            raise ValueError("simulation_reservations_provider_invalid")
        self.session = session
        self.planning_adapter = planning_adapter or SimulationPlanningAdapter()
        self.reservations_provider = reservations_provider

    def __call__(self, *, snapshot, allocation) -> CurrentAllocationValidation:
        if not isinstance(allocation, CapacityAllocation):
            raise ValueError("capacity_allocation_required")
        if allocation.allocation_sha256 != canonical_sha256(allocation.body()):
            raise ValueError("capacity_allocation_hash_mismatch")
        reservations = {} if self.reservations_provider is None else self.reservations_provider()
        quantities = dict(allocation.current_order_quantities)
        if self.session.engine.order_transport_policy == WHOLE_ORDER_POLICY:
            # The coarse capacity solver may propose a partial ticket. Keep only
            # complete tickets, then run the ordinary 3D/safety validation once.
            # No complete ticket is a business rejection, not a runtime failure.
            pending = deepcopy(self.session)
            _apply_reservations(pending, reservations)
            available = {
                str(row["order_id"]): int(row["quantity"])
                for row in pending.pool.pending(pending.day, pending.hour)
            }
            quantities = {
                order_id: quantity
                for order_id, quantity in quantities.items()
                if not (0 < quantity < available.get(order_id, 0))
            }
            if not quantities:
                return CurrentAllocationValidation.create(
                    status="REJECTED",
                    candidate_id=None,
                    current_cargo_ids=(),
                    reason_codes=("CURRENT_WHOLE_ORDER_REQUIRED",),
                    post_check_sha256=None,
                )
        proposal = self.planning_adapter.validate_allocation(
            self.session,
            order_quantities=quantities,
            vehicle_instance_ids=tuple(
                assignment.vehicle_instance_id for assignment in allocation.vehicle_assignments
            ),
            vehicle_type_ids=tuple(
                assignment.vehicle_type_id for assignment in allocation.vehicle_assignments
            ),
            reservations=reservations,
        )
        if len(proposal.candidates) != 1:
            raise ValueError("simulation_current_validation_candidate_count_invalid")
        candidate = proposal.candidates[0]
        safe_statuses = {
            "SAFE_FOR_CONFIRMATION",
            "SAFE_FOR_OPERATOR_CONFIRMATION",
        }
        if candidate.status == "REJECTED_HARD_RULE":
            return CurrentAllocationValidation.create(
                status="REJECTED",
                candidate_id=None,
                current_cargo_ids=(),
                reason_codes=("CURRENT_3D_HARD_RULE_REJECTED",),
                post_check_sha256=None,
            )
        if (
            candidate.status not in safe_statuses
            or not candidate.placements
            or not candidate.post_check
            or candidate.planner_result_sha256 is None
        ):
            return CurrentAllocationValidation.create(
                status="MANUAL_REVIEW",
                candidate_id=None,
                current_cargo_ids=(),
                reason_codes=("CURRENT_3D_VALIDATION_INCOMPLETE",),
                post_check_sha256=None,
            )
        if candidate.loaded_quantities_dict != dict(allocation.current_order_quantities):
            adjusted = _safe_subset_allocation(snapshot, allocation, candidate)
            return CurrentAllocationValidation.create(
                status="SAFE",
                candidate_id=candidate.candidate_id,
                current_cargo_ids=tuple(
                    sorted(str(row.get("cargo_id") or "") for row in candidate.placements)
                ),
                reason_codes=("CURRENT_3D_SAFE_SUBSET",),
                post_check_sha256=canonical_sha256(candidate.post_check),
                allocation_sha256=adjusted.allocation_sha256,
                validated_allocation=adjusted,
                validated_candidate=candidate,
            )
        if tuple(sorted(candidate.vehicle_type_ids)) != allocation.vehicle_type_ids:
            raise ValueError("simulation_current_validation_vehicle_mismatch")
        if tuple(sorted(candidate.vehicle_instance_ids)) != allocation.vehicle_instance_ids:
            raise ValueError("simulation_current_validation_vehicle_instance_mismatch")
        cargo_ids = tuple(sorted(str(row.get("cargo_id") or "") for row in candidate.placements))
        if any(not cargo_id for cargo_id in cargo_ids):
            raise ValueError("simulation_current_validation_cargo_id_invalid")
        expected_cargo_ids = tuple(
            sorted(
                str(cargo_id)
                for order in snapshot.active_orders
                for order_id, quantity in allocation.current_order_quantities
                if str(order.get("order_id") or "") == order_id
                for cargo_id in tuple(order.get("cargo_ids") or ())[:quantity]
            )
        )
        if cargo_ids != expected_cargo_ids:
            raise ValueError("simulation_current_validation_placement_mismatch")
        post_check_sha256 = canonical_sha256(
            {
                "contract_version": "loadagent-current-allocation-post-check-v1",
                "source_snapshot_sha256": snapshot.snapshot_sha256,
                "allocation_sha256": allocation.allocation_sha256,
                "candidate_id": candidate.candidate_id,
                "candidate_sha256": candidate.candidate_sha256,
                "post_check": list(candidate.post_check),
                "planner_result_sha256": candidate.planner_result_sha256,
            }
        )
        return CurrentAllocationValidation.create(
            status="SAFE",
            candidate_id=candidate.candidate_id,
            current_cargo_ids=cargo_ids,
            reason_codes=("CURRENT_3D_RULES_VERIFIED",),
            post_check_sha256=post_check_sha256,
            allocation_sha256=allocation.allocation_sha256,
            validated_candidate=candidate,
        )


__all__ = [
    "CandidateProposal",
    "ProposalSet",
    "SIMULATION_PROPOSAL_VERSION",
    "SimulationCurrentAllocationValidator",
    "SimulationPlanningAdapter",
    "simulation_state_sha256",
]
