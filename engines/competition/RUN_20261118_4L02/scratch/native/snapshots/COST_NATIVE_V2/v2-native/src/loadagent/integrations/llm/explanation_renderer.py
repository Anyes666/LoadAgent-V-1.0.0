"""Trusted renderers for immutable explanation fact bindings."""

from __future__ import annotations

from copy import deepcopy
from typing import Protocol

from src.loadagent.integrations.llm.explanation_context import (
    ExplanationContext,
    ExplanationContextValidationError,
)
from src.loadagent.integrations.llm.explanation_grounding import validate_claims
from src.loadagent.integrations.llm.explanation_policy import (
    EXPLANATION_VERSION,
    build_evidence_pack,
)


class ExplanationProvider(Protocol):
    """Compatibility protocol; providers cannot render final business text."""

    def propose_risk_plan(self, audience: str) -> dict: ...


def _format_fact(binding: dict) -> str:
    value = binding["value"]
    if binding["value_type"] == "list_length":
        return str(len(value))
    if value is None:
        return "不可用"
    if isinstance(value, bool):
        return "true" if value else "false"
    if binding.get("unit") == "%" and isinstance(value, (int, float)):
        return f"{float(value) * 100:.1f}"
    return str(value)


def _render_segments(segments: list[dict], bindings: dict[str, dict]) -> str:
    rendered = []
    for segment in segments:
        if segment["type"] == "text":
            rendered.append(segment["text"])
        else:
            rendered.append(_format_fact(bindings[segment["binding_id"]]))
    return "".join(rendered)


def _validation_failure(audience: str, errors: list[dict]) -> dict:
    return {
        "explanation_version": EXPLANATION_VERSION,
        "status": "explanation_validation_failed",
        "audience": audience,
        "errors": errors,
        "claims": [],
        "summary": "",
        "evidence": {},
        "bindings": {},
        "rendered_text": "",
        "solver_fallback_applied": None,
        "explanation_fallback_applied": False,
        "expression_source": "local_template",
        "validation_errors": errors,
    }


def _result(
    context: ExplanationContext,
    pack: dict,
    summary_segments: list[dict],
    claims: list[dict],
    *,
    fallback: bool,
    source: str,
    validation_errors: list[dict],
) -> dict:
    rendered_claims = deepcopy(claims)
    for claim in rendered_claims:
        claim["message"] = _render_segments(claim["segments"], pack["bindings"])
    summary = _render_segments(summary_segments, pack["bindings"])
    return {
        "explanation_version": pack["explanation_version"],
        "status": "ok",
        "audience": pack["audience"],
        "errors": [],
        "claims": rendered_claims,
        "summary": summary,
        "evidence": deepcopy(pack["evidence"]),
        "bindings": deepcopy(pack["bindings"]),
        "rendered_text": summary
        + "\n"
        + "\n".join(f"- {claim['message']}" for claim in rendered_claims),
        "solver_fallback_applied": context.data["solver_fallback_applied"],
        "explanation_fallback_applied": fallback,
        "expression_source": source,
        "validation_errors": validation_errors,
    }


def render_explanation(
    decision: dict,
    audience: str = "dispatcher",
    provider: ExplanationProvider | None = None,
) -> dict:
    """Render business facts only from a valid Phase 2.5 Decision Result."""
    try:
        context = ExplanationContext.from_decision(decision)
    except ExplanationContextValidationError as exc:
        return _validation_failure(audience, exc.errors)
    pack = build_evidence_pack(context, audience)
    policy_errors = validate_claims(context, pack["claims"], pack["bindings"])
    if policy_errors:
        return _validation_failure(audience, policy_errors)
    # The provider argument is retained for API compatibility only.  It is
    # intentionally never called: models may choose a risk layout plan, but
    # they cannot generate or rewrite any final business wording.
    return _result(
        context,
        pack,
        pack["summary_segments"],
        pack["claims"],
        fallback=False,
        source="local_template",
        validation_errors=[],
    )


def attach_explanation(
    decision: dict,
    audience: str = "dispatcher",
    provider: ExplanationProvider | None = None,
) -> dict:
    """Return a copy with optional explanation, never changing the decision."""
    explained = deepcopy(decision)
    explained["explanation"] = render_explanation(decision, audience, provider)
    return explained
