"""实验契约与默认参数（dynamic-dispatch-v1）。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Sequence

VERSION = "dynamic-dispatch-v1"
DEFAULT_SEED = 20260813
DEFAULT_DAYS = 3
DEFAULT_ORDERS_PER_DAY = 20
DEFAULT_URGENT_RATIO = 0.10
DEFAULT_FRESH_RATIO = 0.03
DEFAULT_FRAGILE_RATIO = 0.15
DEFAULT_DAY_START_HOUR = 7.0
DEFAULT_DAY_END_HOUR = 21.0

MIN_UTILIZATION_H = 0.80
DISPATCH_UTILIZATION = 0.90  # S1 非强制发车触发利用率（B004 最低门槛之上的触发阈值）
MAX_DELAY_DAYS = 1
WHOLE_ORDER_POLICY = "WHOLE_ORDER_SAME_VEHICLE_V1"
LEGACY_SPLIT_POLICY = "LEGACY_SPLIT_RESEARCH_V1"
DENSITY_DELTA = 5.0

DEFAULT_LANE = "LY-BJ"
DEFAULT_DEEP_CHECK = "capacity_only"  # 演示默认不跑 3D；要坐标/规则后检用 block_space
DEFAULT_TIME_BUDGET_SECONDS = 30.0
DEFAULT_COST_MODE = "quote"  # 报价为主；"model" 用论文 4 项成本模型

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"

_CURRENT_VALIDATION_STATUSES = {"SAFE", "MANUAL_REVIEW", "REJECTED"}
_SHA256_PATTERN = re.compile(r"^[A-Fa-f0-9]{64}$")


class RollingDispatchAdvisorError(ValueError):
    """Raised when advice inputs or dependency results violate the contract."""


def _validation_required_text(value: Any, reason: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise RollingDispatchAdvisorError(reason)
    return result


def _validation_sha256(
    value: Any,
    reason: str,
    *,
    optional: bool = False,
) -> str | None:
    if optional and value is None:
        return None
    result = str(value or "").strip()
    if not _SHA256_PATTERN.fullmatch(result):
        raise RollingDispatchAdvisorError(reason)
    return result.upper()


def _validation_unique_sorted_text(
    values: Sequence[Any],
    reason: str,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise RollingDispatchAdvisorError(reason)
    try:
        result = tuple(sorted(_validation_required_text(value, reason) for value in values))
    except TypeError as exc:
        raise RollingDispatchAdvisorError(reason) from exc
    if len(set(result)) != len(result):
        raise RollingDispatchAdvisorError(reason)
    return result


@dataclass(frozen=True)
class CurrentAllocationValidation:
    status: str
    candidate_id: str | None
    current_cargo_ids: tuple[str, ...]
    reason_codes: tuple[str, ...]
    post_check_sha256: str | None
    allocation_sha256: str | None = None
    validated_allocation: Any | None = None
    validated_candidate: Any | None = None

    @classmethod
    def create(
        cls,
        *,
        status: str,
        candidate_id: str | None,
        current_cargo_ids: Sequence[str],
        reason_codes: Sequence[str],
        post_check_sha256: str | None,
        allocation_sha256: str | None = None,
        validated_allocation: Any | None = None,
        validated_candidate: Any | None = None,
    ) -> "CurrentAllocationValidation":
        resolved_status = str(status or "").strip().upper()
        if resolved_status not in _CURRENT_VALIDATION_STATUSES:
            raise RollingDispatchAdvisorError("current_validation_status_invalid")
        candidate = (
            None
            if candidate_id is None
            else _validation_required_text(
                candidate_id,
                "current_candidate_id_required",
            )
        )
        cargo_ids = _validation_unique_sorted_text(
            current_cargo_ids,
            "current_validation_cargo_ids_invalid",
        )
        reasons = _validation_unique_sorted_text(
            reason_codes,
            "current_validation_reason_codes_invalid",
        )
        post_check = _validation_sha256(
            post_check_sha256,
            "current_post_check_sha256_invalid",
            optional=True,
        )
        allocation_hash = _validation_sha256(
            allocation_sha256,
            "safe_allocation_sha256_required",
            optional=True,
        )
        if resolved_status == "SAFE":
            if candidate is None:
                raise RollingDispatchAdvisorError("safe_candidate_id_required")
            if post_check is None:
                raise RollingDispatchAdvisorError("safe_post_check_sha256_required")
            if allocation_hash is None:
                raise RollingDispatchAdvisorError("safe_allocation_sha256_required")
            if (
                validated_allocation is not None
                and str(getattr(validated_allocation, "allocation_sha256", "")) != allocation_hash
            ):
                raise RollingDispatchAdvisorError("validated_allocation_sha256_mismatch")
            if (
                validated_candidate is not None
                and str(getattr(validated_candidate, "candidate_id", "")) != candidate
            ):
                raise RollingDispatchAdvisorError("validated_candidate_id_mismatch")
        elif (
            candidate is not None
            or cargo_ids
            or post_check is not None
            or allocation_hash is not None
            or validated_allocation is not None
            or validated_candidate is not None
        ):
            raise RollingDispatchAdvisorError("non_safe_current_validation_payload_forbidden")
        return cls(
            status=resolved_status,
            candidate_id=candidate,
            current_cargo_ids=cargo_ids,
            reason_codes=reasons,
            post_check_sha256=post_check,
            allocation_sha256=allocation_hash,
            validated_allocation=validated_allocation,
            validated_candidate=validated_candidate,
        )


def load_lane_fixture(lane_id: str = DEFAULT_LANE) -> dict:
    """加载线路参数 fixture（车型池/报价/成本参数/运价表）。"""
    path = FIXTURE_DIR / f"lane_{lane_id.lower().replace('-', '_')}.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)
