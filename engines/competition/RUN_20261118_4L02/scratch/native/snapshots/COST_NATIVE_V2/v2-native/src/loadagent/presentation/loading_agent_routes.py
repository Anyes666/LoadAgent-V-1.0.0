"""Candidate opt-in routes. Requests have no solver, control or write capability."""

import asyncio
from uuid import uuid4

from starlette.responses import JSONResponse
from starlette.routing import Route

from src.loadagent.application.explanation.agent import (
    explain_loading_evidence,
    realtime_agent_evidence,
)
from src.loadagent.application.explanation.loading_risks import build_loading_risk_view
from src.loadagent.application.realtime.calendar_evidence import build_calendar_evidence


def enrich_loading_projection(snapshot, projection):
    risks = build_loading_risk_view(snapshot, projection["model"])
    projection["live_scene"]["loading_risks"] = risks
    for vehicle in projection["model"]["vehicles"]:
        for box in vehicle["boxes"]:
            box["risk_codes"] = sorted(
                {
                    c["rule_id"]
                    for c in risks["cards"]
                    if c["vehicle_id"] == vehicle["vehicle_id"]
                    and box["cargo_id"] in c["cargo_ids"]
                }
            )
    return projection


def validate_agent_request(body):
    allowed = {
        "question",
        "risk_fingerprint",
        "vehicle_id",
        "risk_id",
        "previous_query",
        "use_llm",
        "at",
        "temporal_scope",
        "artifact_fingerprint",
    }
    if not isinstance(body, dict) or set(body) - allowed:
        raise ValueError("agent_request_fields_invalid")
    if not isinstance(body.get("question"), str) or not 0 < len(body["question"].strip()) <= 800:
        raise ValueError("agent_question_length_invalid")
    if body.get("use_llm", False) not in (True, False):
        raise ValueError("agent_model_flag_invalid")
    return body


def answer_evidence(evidence, body, config):
    from src.loadagent.integrations.llm.loading_answer_provider import LoadingAnswerProvider

    provider, unavailable = None, None
    if body.get("use_llm") is True:
        if config.get("enabled") is not True:
            unavailable = "LLM_NOT_ENABLED"
        else:
            provider = LoadingAnswerProvider(
                model=config.get("model") or None,
                timeout_seconds=min(int(config.get("timeout_seconds", 20)), 30),
                max_retries=0,
            )
            if not provider.available:
                provider, unavailable = None, "LLM_NOT_CONFIGURED"
    result = explain_loading_evidence(
        evidence,
        body["question"],
        provider=provider,
        previous_query=body.get("previous_query"),
        risk_id=body.get("risk_id"),
    )
    if unavailable:
        result.update(mode="LOCAL_FALLBACK", error_type=unavailable)
    # Identical grounded facts still represent a new user request. Streamlit
    # must receive a changed value so a completed follow-up clears its spinner.
    result["response_id"] = uuid4().hex
    return result


def live_agent_routes(manager, config):
    async def explain(request):
        from src.loadagent.presentation.calendar_projection import calendar_projection

        try:
            body = validate_agent_request(await request.json())
            run = manager.runs.get(request.path_params["run_id"])
            if run is None:
                return JSONResponse({"error": "运行不存在"}, status_code=404)
            snapshot = await asyncio.to_thread(run.snapshot)
            projection = await asyncio.to_thread(calendar_projection, snapshot)
            risks = build_loading_risk_view(snapshot, projection["model"])
            if risks["fingerprint"] != body.get("risk_fingerprint"):
                return JSONResponse({"error": "当前事实已变化，请刷新后再解读"}, status_code=409)
            calendar = build_calendar_evidence(
                snapshot, projection, vehicle_id=body.get("vehicle_id")
            )
            evidence = realtime_agent_evidence(calendar, projection_risks=risks)
            result = await asyncio.to_thread(answer_evidence, evidence, body, config)
            result["source_risk_fingerprint"] = risks["fingerprint"]
            current = await asyncio.to_thread(run.snapshot)
            current_risks = build_loading_risk_view(current, calendar_projection(current)["model"])
            result["stale"] = current_risks["fingerprint"] != risks["fingerprint"]
            return JSONResponse(result)
        except (ValueError, TypeError, KeyError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    return [Route("/calendar/runs/{run_id}/agent", explain, methods=["POST"])]


def install_loading_agent_routes(app, manager, config):
    # Starlette resolves routes in declaration order; the legacy action wildcard
    # must remain after the explicit read-only agent endpoint.
    index = next(
        i for i, route in enumerate(app.routes) if route.path == "/calendar/runs/{run_id}/{action}"
    )
    app.routes[index:index] = live_agent_routes(manager, config)
