"""Standalone Starlette realtime service factory."""

from __future__ import annotations
import asyncio, json
from datetime import datetime, timezone
from pathlib import Path
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket
from src.loadagent.application.realtime.models import parse_plan


def create_realtime_app(manager):
    async def health(request):
        return JSONResponse({"status": "ok", "service": "loadagent-realtime"})

    async def create_run(request):
        body = await request.json()
        rid = str(body["simulation_run_id"])
        run = manager.create(
            rid,
            str(body["lane_id"]),
            datetime.fromisoformat(body["start_at"]) if body.get("start_at") else None,
        )
        return JSONResponse(run.snapshot(), status_code=201)

    async def get_run(request):
        run = manager.runs.get(request.path_params["run_id"]) or manager.load_existing(
            request.path_params["run_id"]
        )
        return JSONResponse(
            run.snapshot() if run else {"error": "run_not_found"}, status_code=200 if run else 404
        )

    async def plan(request):
        run = manager.runs.get(request.path_params["run_id"])
        if not run:
            return JSONResponse({"error": "run_not_found"}, 404)
        run.load_plan(parse_plan(await request.json(), run.run_id))
        return JSONResponse(run.snapshot())

    async def input_event(request):
        run = manager.runs.get(request.path_params["run_id"])
        if not run:
            return JSONResponse({"error": "run_not_found"}, 404)
        body = await request.json()
        idem = str(body.get("idempotency_key") or body.get("event_id") or "")
        if not idem:
            return JSONResponse({"error": "idempotency_key_required"}, 400)
        from src.loadagent.application.realtime.models import RealtimePlanEvent

        event = RealtimePlanEvent(
            str(body.get("event_id") or idem),
            datetime.now(timezone.utc),
            str(body.get("kind") or "").upper(),
            dict(body.get("payload") or {}),
            idem,
            0,
        )
        run._apply(event)
        return JSONResponse(run.snapshot())

    async def control(request):
        run = manager.runs.get(request.path_params["run_id"])
        if not run:
            return JSONResponse({"error": "run_not_found"}, 404)
        run.control((await request.json()).get("action"))
        return JSONResponse(run.snapshot())

    async def stream(ws: WebSocket):
        rid = ws.path_params["run_id"]
        run = manager.runs.get(rid) or manager.load_existing(rid)
        await ws.accept()
        if not run:
            await ws.send_json({"type": "error", "payload": {"error": "run_not_found"}})
            await ws.close()
            return
        queue = asyncio.Queue()
        run.subscribe(queue, asyncio.get_running_loop())
        try:
            last_seq = int(ws.query_params.get("last_seq") or 0)
            await ws.send_json(
                {
                    "type": "snapshot",
                    "simulation_run_id": rid,
                    "seq": run._seq,
                    "payload": run.snapshot(),
                }
            )
            if last_seq > 0:
                history = run.log.read()
                oldest = min((int(e.get("seq", 0)) for e in history), default=run._seq + 1)
                if history and last_seq < oldest - 1:
                    await ws.send_json(
                        {
                            "type": "snapshot",
                            "simulation_run_id": rid,
                            "seq": run._seq,
                            "payload": {**run.snapshot(), "recovery_reason": "sequence_gap"},
                        }
                    )
                else:
                    for event in run.events_after(last_seq):
                        await ws.send_json(event)
            while True:
                await ws.send_json(await queue.get())
        except Exception:
            pass
        finally:
            run.unsubscribe(queue)

    routes = [
        Route("/healthz", health),
        Route("/api/realtime/runs", create_run, methods=["POST"]),
        Route("/api/realtime/runs/{run_id}", get_run),
        Route("/api/realtime/runs/{run_id}/plan", plan, methods=["POST"]),
        Route("/api/realtime/runs/{run_id}/control", control, methods=["POST"]),
        Route("/api/realtime/runs/{run_id}/input", input_event, methods=["POST"]),
        WebSocketRoute("/api/realtime/runs/{run_id}/stream", stream),
    ]
    return Starlette(routes=routes)
