"""Small, stable contracts for the enterprise shadow-trial layer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


ENTERPRISE_CONTRACT_VERSION = "loadagent-enterprise-shadow-v1"
FIELD_MAPPING_VERSION = "operator-input-v1"
REPLAY_CONTRACT_VERSION = "loadagent-enterprise-replay-v1"


class TaskStatus(str, Enum):
    DRAFT = "DRAFT"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    ARCHIVED = "ARCHIVED"


class SafetyStatus(str, Enum):
    OK = "OK"
    WARN = "WARN"
    BLOCK = "BLOCK"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class SnapshotPayload:
    filename: str
    raw_bytes: bytes
    raw_sha256: str
    normalized_bytes: bytes
    normalized_sha256: str
    row_count: int
    source: str
    field_mapping_version: str
    mapping: dict[str, Any]


@dataclass(frozen=True)
class TaskCreation:
    task_id: str
    cargo_snapshot_id: str
    vehicle_snapshot_id: str
