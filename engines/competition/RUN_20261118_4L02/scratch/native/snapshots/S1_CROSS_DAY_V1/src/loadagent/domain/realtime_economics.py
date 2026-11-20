"""Explicit, evidence-backed economic inputs for realtime shadow decisions."""

from __future__ import annotations

import math
import re
from typing import Any, Mapping

from .operational_contracts import MoneyAmount, ValueStatus

ECONOMIC_EVIDENCE_VERSION = "loadagent-realtime-economic-evidence-v1"
ECONOMIC_COMPONENTS = (
    "unit_revenue",
    "unit_attributable_cost",
    "dispatch_cost",
    "backhaul_revenue",
    "backhaul_cost",
    "waiting_cost_per_hour",
    "handling_cost",
    "rehandling_cost",
    "breach_cost",
)
_HASH = re.compile(r"^[0-9a-fA-F]{64}$")


def money_from_evidence(value: Any, field: str) -> MoneyAmount:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field}_money_mapping_required")
    unknown = sorted(set(value) - {"status", "amount_yuan", "evidence_sha256"})
    if unknown:
        raise ValueError(f"{field}_unknown_fields:{','.join(unknown)}")
    try:
        status = ValueStatus(value.get("status"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field}_status_invalid") from exc
    amount = value.get("amount_yuan")
    evidence = value.get("evidence_sha256")
    if status is ValueStatus.KNOWN:
        if (
            isinstance(amount, bool)
            or not isinstance(amount, (int, float))
            or not math.isfinite(float(amount))
        ):
            raise ValueError(f"{field}_known_amount_required")
        if not isinstance(evidence, str) or not _HASH.fullmatch(evidence):
            raise ValueError(f"{field}_evidence_sha256_required")
        return MoneyAmount.known(float(amount), evidence.upper())
    if amount is not None or evidence is not None:
        raise ValueError(f"{field}_unknown_amount_and_evidence_must_be_null")
    return MoneyAmount(status)


def validate_economic_evidence(
    value: Any, *, prefix: str = "economic_evidence"
) -> dict[str, dict[str, Any]]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{prefix}_mapping_required")
    unknown = sorted(set(value) - set(ECONOMIC_COMPONENTS))
    if unknown:
        raise ValueError(f"{prefix}_unknown_fields:{','.join(unknown)}")
    result = {}
    for field, raw in value.items():
        money = money_from_evidence(raw, f"{prefix}.{field}")
        result[field] = {
            "status": money.status.value,
            "amount_yuan": money.amount_yuan,
            "evidence_sha256": money.evidence_sha256,
        }
    return result
