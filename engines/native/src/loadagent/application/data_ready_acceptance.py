"""Machine-readable self-check for the data-ready foundation."""

from __future__ import annotations

from typing import Any, Mapping

from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.runtime_guardrails import (
    DataReadyRuntimeConfig,
    RuntimeContractError,
)


FOUNDATION_ACCEPTANCE_VERSION = "loadagent-data-ready-acceptance-v1"
REQUIRED_SCHEMA_IDS = frozenset(
    {
        "loadagent-data-ready-contract-v1",
        "loadagent-decision-snapshot-v1",
        "loadagent-load-event-v1",
        "loadagent-expert-policy-v1",
    }
)


def verify_foundation_contracts(
    *,
    config: Mapping[str, Any],
    schemas: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    try:
        runtime = DataReadyRuntimeConfig.from_mapping(config)
    except RuntimeContractError as exc:
        runtime_status = None
        checks.append({"check": "FAIL_CLOSED_RUNTIME", "status": "FAIL", "detail": str(exc)})
    else:
        runtime_status = runtime.status()
        checks.append(
            {
                "check": "FAIL_CLOSED_RUNTIME",
                "status": "PASS",
                "detail": runtime_status["status"],
            }
        )
    schema_ids = {str(document.get("$id") or "") for document in schemas.values()}
    missing = sorted(REQUIRED_SCHEMA_IDS - schema_ids)
    checks.append(
        {
            "check": "REQUIRED_SCHEMAS",
            "status": "PASS" if not missing else "FAIL",
            "detail": "" if not missing else ",".join(missing),
        }
    )
    invalid_schema_names = sorted(
        name
        for name, document in schemas.items()
        if document.get("$schema") != "https://json-schema.org/draft/2020-12/schema"
    )
    checks.append(
        {
            "check": "SCHEMA_DIALECT",
            "status": "PASS" if not invalid_schema_names else "FAIL",
            "detail": "" if not invalid_schema_names else ",".join(invalid_schema_names),
        }
    )
    passed = all(item["status"] == "PASS" for item in checks)
    body = {
        "contract_version": FOUNDATION_ACCEPTANCE_VERSION,
        "status": "FOUNDATION_READY" if passed else "FOUNDATION_BLOCKED",
        "runtime": runtime_status,
        "checks": checks,
        "optimization_status": "BLOCKED_DATA_ACCESS",
        "production_release_allowed": False,
        "evidence_scope": "ENGINEERING_FOUNDATION_ONLY",
    }
    return {**body, "report_sha256": canonical_sha256(body)}


__all__ = [
    "FOUNDATION_ACCEPTANCE_VERSION",
    "REQUIRED_SCHEMA_IDS",
    "verify_foundation_contracts",
]
