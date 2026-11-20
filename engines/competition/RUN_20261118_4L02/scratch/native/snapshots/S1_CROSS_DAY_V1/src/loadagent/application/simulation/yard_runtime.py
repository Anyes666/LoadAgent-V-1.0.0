"""Seven fixed lane bays with deterministic off-site FIFO queues."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any, Mapping

from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.warehouse_events import WarehouseEvent, WarehouseEventType

from .arrival_plan import VEHICLE_TYPE_IDS


from src.loadagent.domain.fixed_warehouse import LANE_BAYS

YARD_STATE_VERSION = "loadagent-seven-lane-yard-state-v1"


class YardIntegrityError(RuntimeError):
    """Raised when a yard command would violate an authoritative invariant."""


class SevenLaneYardRuntime:
    """Project vehicle arrivals into seven fixed bays and lane-local queues."""

    def __init__(self) -> None:
        self._bays = {
            lane_name: {
                "bay_id": bay_id,
                "lane_id": lane_id,
                "lane_name": lane_name,
                "vehicle_id": None,
            }
            for bay_id, lane_id, lane_name in LANE_BAYS
        }
        self._queues = {lane_name: [] for _, _, lane_name in LANE_BAYS}
        self._vehicles: dict[str, dict[str, Any]] = {}
        self._events: list[WarehouseEvent] = []
        self._processed_events: dict[str, str] = {}
        self._scenario_id: str | None = None
        self._sequence = 0

    def _append_event(
        self,
        *,
        event_type: WarehouseEventType,
        vehicle_id: str,
        simulated_at: datetime,
        causation_id: str,
        payload: dict[str, Any],
    ) -> None:
        self._sequence += 1
        event_id = f"YARD-{self._sequence:08d}-{event_type.value}-{vehicle_id}"
        self._events.append(
            WarehouseEvent(
                event_id=event_id,
                scenario_id=str(self._scenario_id),
                event_type=event_type,
                entity_type="VEHICLE",
                entity_id=vehicle_id,
                simulated_at=simulated_at,
                recorded_at=simulated_at,
                source_sequence=self._sequence,
                source="FULL_AUTO_YARD",
                actor_role="SYSTEM_SIMULATOR",
                planned_or_actual="ACTUAL",
                idempotency_key=event_id,
                causation_id=causation_id,
                correlation_id=str(self._scenario_id),
                payload=payload,
            )
        )

    def process_event(self, event: WarehouseEvent) -> dict[str, Any]:
        if event.event_type is not WarehouseEventType.VEHICLE_AVAILABLE:
            raise ValueError("yard_vehicle_available_event_required")
        previous_hash = self._processed_events.get(event.event_id)
        if previous_hash is not None:
            if previous_hash != event.event_sha256:
                raise YardIntegrityError("yard_event_id_payload_conflict")
            return self.snapshot()
        if self._scenario_id is None:
            self._scenario_id = event.scenario_id
        elif self._scenario_id != event.scenario_id:
            raise YardIntegrityError("yard_scenario_conflict")
        vehicle_id = str(event.entity_id).strip()
        payload_vehicle_id = str(event.payload.get("vehicle_id") or "").strip()
        lane_name = str(event.payload.get("lane") or "").strip()
        vehicle_type = str(event.payload.get("vehicle_type") or "").strip()
        if payload_vehicle_id != vehicle_id:
            raise YardIntegrityError("yard_vehicle_identity_mismatch")
        if vehicle_id in self._vehicles:
            raise YardIntegrityError("yard_vehicle_id_duplicate")
        if lane_name not in self._bays:
            raise ValueError("yard_lane_unknown")
        if vehicle_type not in VEHICLE_TYPE_IDS:
            raise ValueError("yard_vehicle_type_unknown")
        bay = self._bays[lane_name]
        vehicle = {
            "vehicle_id": vehicle_id,
            "vehicle_type": vehicle_type,
            "lane_name": lane_name,
            "expected_cost_yuan": event.payload.get("expected_cost_yuan"),
            "backhaul": deepcopy(event.payload.get("backhaul")),
            "bay_id": None,
            "status": "QUEUED",
            "arrived_at": event.simulated_at.isoformat(),
        }
        self._vehicles[vehicle_id] = vehicle
        if bay["vehicle_id"] is None:
            bay["vehicle_id"] = vehicle_id
            vehicle["bay_id"] = bay["bay_id"]
            vehicle["status"] = "AT_BAY"
            derived_type = WarehouseEventType.VEHICLE_BAY_ASSIGNED
        else:
            self._queues[lane_name].append(vehicle_id)
            derived_type = WarehouseEventType.VEHICLE_QUEUED
        self._processed_events[event.event_id] = event.event_sha256
        self._append_event(
            event_type=derived_type,
            vehicle_id=vehicle_id,
            simulated_at=event.simulated_at,
            causation_id=event.event_id,
            payload={
                "bay_id": vehicle["bay_id"],
                "lane_id": bay["lane_id"],
                "lane_name": lane_name,
                "vehicle_type": vehicle_type,
                "queue_position": (
                    len(self._queues[lane_name]) if vehicle["status"] == "QUEUED" else 0
                ),
            },
        )
        return self.snapshot()

    def record_simulated_dispatch(
        self,
        *,
        vehicle_id: str,
        simulated_at: datetime,
        causation_id: str,
    ) -> dict[str, Any]:
        vehicle = self._vehicles.get(str(vehicle_id).strip())
        if vehicle is None:
            raise YardIntegrityError("yard_vehicle_not_found")
        if vehicle["status"] != "AT_BAY":
            raise YardIntegrityError("yard_dispatch_vehicle_not_at_bay")
        lane_name = vehicle["lane_name"]
        bay = self._bays[lane_name]
        if bay["vehicle_id"] != vehicle["vehicle_id"]:
            raise YardIntegrityError("yard_bay_projection_mismatch")
        bay["vehicle_id"] = None
        vehicle["status"] = "DISPATCHED"
        vehicle["bay_id"] = None
        self._append_event(
            event_type=WarehouseEventType.VEHICLE_BAY_RELEASED,
            vehicle_id=vehicle["vehicle_id"],
            simulated_at=simulated_at,
            causation_id=str(causation_id),
            payload={
                "bay_id": bay["bay_id"],
                "lane_id": bay["lane_id"],
                "lane_name": lane_name,
            },
        )
        if self._queues[lane_name]:
            next_vehicle_id = self._queues[lane_name].pop(0)
            next_vehicle = self._vehicles[next_vehicle_id]
            next_vehicle["status"] = "AT_BAY"
            next_vehicle["bay_id"] = bay["bay_id"]
            bay["vehicle_id"] = next_vehicle_id
            self._append_event(
                event_type=WarehouseEventType.VEHICLE_ADVANCED,
                vehicle_id=next_vehicle_id,
                simulated_at=simulated_at,
                causation_id=self._events[-1].event_id,
                payload={
                    "bay_id": bay["bay_id"],
                    "lane_id": bay["lane_id"],
                    "lane_name": lane_name,
                    "previous_vehicle_id": vehicle["vehicle_id"],
                },
            )
        return self.snapshot()

    def events(self) -> tuple[WarehouseEvent, ...]:
        return tuple(self._events)

    def export_state(self) -> dict[str, Any]:
        body = {
            "contract_version": YARD_STATE_VERSION,
            "scenario_id": self._scenario_id,
            "sequence": self._sequence,
            "bays": deepcopy(self._bays),
            "waiting_queues": deepcopy(self._queues),
            "vehicles": deepcopy(self._vehicles),
            "events": [event.to_dict() for event in self._events],
            "processed_events": dict(self._processed_events),
        }
        return {**body, "state_sha256": canonical_sha256(body)}

    @classmethod
    def from_state(cls, state: Mapping[str, Any]) -> "SevenLaneYardRuntime":
        raw = deepcopy(dict(state))
        state_sha256 = str(raw.pop("state_sha256", "")).upper()
        if raw.get("contract_version") != YARD_STATE_VERSION:
            raise YardIntegrityError("yard_state_contract_version_invalid")
        if not state_sha256 or canonical_sha256(raw) != state_sha256:
            raise YardIntegrityError("yard_state_sha256_mismatch")
        runtime = cls()
        runtime._scenario_id = raw.get("scenario_id")
        runtime._sequence = int(raw["sequence"])
        runtime._bays = deepcopy(dict(raw["bays"]))
        runtime._queues = deepcopy(dict(raw["waiting_queues"]))
        runtime._vehicles = deepcopy(dict(raw["vehicles"]))
        runtime._processed_events = deepcopy(dict(raw["processed_events"]))
        runtime._events = [
            WarehouseEvent(
                event_id=event["event_id"],
                scenario_id=event["scenario_id"],
                event_type=event["event_type"],
                entity_type=event["entity_type"],
                entity_id=event["entity_id"],
                simulated_at=datetime.fromisoformat(event["simulated_at"]),
                recorded_at=datetime.fromisoformat(event["recorded_at"]),
                source_sequence=event["source_sequence"],
                source=event["source"],
                actor_role=event["actor_role"],
                planned_or_actual=event["planned_or_actual"],
                idempotency_key=event["idempotency_key"],
                causation_id=event["causation_id"],
                correlation_id=event["correlation_id"],
                payload=event["payload"],
                event_sha256=event["event_sha256"],
            )
            for event in raw["events"]
        ]
        runtime._validate_projection()
        return runtime

    def _validate_projection(self) -> None:
        expected_lanes = {lane_name for _, _, lane_name in LANE_BAYS}
        if set(self._bays) != expected_lanes or set(self._queues) != expected_lanes:
            raise YardIntegrityError("yard_state_projection_invalid")
        placements: dict[str, str] = {}
        for bay_id, lane_id, lane_name in LANE_BAYS:
            bay = self._bays[lane_name]
            if (
                bay.get("bay_id") != bay_id
                or bay.get("lane_id") != lane_id
                or bay.get("lane_name") != lane_name
            ):
                raise YardIntegrityError("yard_state_projection_invalid")
            vehicle_id = bay.get("vehicle_id")
            if vehicle_id is not None:
                if vehicle_id in placements:
                    raise YardIntegrityError("yard_state_projection_invalid")
                placements[vehicle_id] = "AT_BAY"
        for lane_name, queue in self._queues.items():
            if not isinstance(queue, list):
                raise YardIntegrityError("yard_state_projection_invalid")
            for vehicle_id in queue:
                if vehicle_id in placements:
                    raise YardIntegrityError("yard_state_projection_invalid")
                placements[vehicle_id] = "QUEUED"
        for vehicle_id, vehicle in self._vehicles.items():
            status = vehicle.get("status")
            lane_name = vehicle.get("lane_name")
            if (
                vehicle.get("vehicle_id") != vehicle_id
                or lane_name not in expected_lanes
                or status not in {"AT_BAY", "QUEUED", "DISPATCHED"}
            ):
                raise YardIntegrityError("yard_state_projection_invalid")
            if status == "DISPATCHED":
                if vehicle_id in placements or vehicle.get("bay_id") is not None:
                    raise YardIntegrityError("yard_state_projection_invalid")
                continue
            if placements.get(vehicle_id) != status:
                raise YardIntegrityError("yard_state_projection_invalid")
            expected_bay = self._bays[lane_name]["bay_id"] if status == "AT_BAY" else None
            if vehicle.get("bay_id") != expected_bay:
                raise YardIntegrityError("yard_state_projection_invalid")
        if set(placements) != {
            vehicle_id
            for vehicle_id, vehicle in self._vehicles.items()
            if vehicle.get("status") != "DISPATCHED"
        }:
            raise YardIntegrityError("yard_state_projection_invalid")

    def snapshot(self) -> dict[str, Any]:
        body = {
            "bays": [deepcopy(self._bays[lane_name]) for _, _, lane_name in LANE_BAYS],
            "waiting_queues": {
                lane_name: list(self._queues[lane_name]) for _, _, lane_name in LANE_BAYS
            },
            "vehicles": [
                deepcopy(self._vehicles[vehicle_id]) for vehicle_id in sorted(self._vehicles)
            ],
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
            "production_release_allowed": False,
        }
        return {**body, "state_sha256": canonical_sha256(body)}


__all__ = [
    "LANE_BAYS",
    "YARD_STATE_VERSION",
    "SevenLaneYardRuntime",
    "YardIntegrityError",
]
