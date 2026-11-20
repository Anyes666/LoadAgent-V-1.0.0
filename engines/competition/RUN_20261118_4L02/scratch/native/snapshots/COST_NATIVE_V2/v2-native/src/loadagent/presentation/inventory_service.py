"""Headless inventory API mounted on the existing workbench backend."""

from __future__ import annotations

import asyncio
import json

from starlette.responses import JSONResponse
from starlette.routing import Route

from src.loadagent.domain.inventory import InventoryError


def routes(service):
    async def endpoint(request):
        try:
            if request.method == "GET":
                operation = service.store.replay if request.url.path.endswith("/replay") else service.store.snapshot
                return JSONResponse(await asyncio.to_thread(operation))
            if request.url.path.endswith("/initialize"):
                return JSONResponse(await asyncio.to_thread(service.store.initialize))
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 512 * 1024:
                    return JSONResponse({"code": "BODY_TOO_LARGE"}, status_code=413)
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise InventoryError("OBJECT_REQUIRED")
            operations = {"/planning": service.plan, "/cost/advice": service.cost_advise,
                          "/cost/accept": service.cost_accept, "/cost/feedback": service.cost_feedback,
                          "/cost/review": service.cost_review,
                          "/cost/loop/start": service.cost_loop_start,
                          "/cost/loop/advance": service.cost_loop_advance,
                          "/cost/execution/schedule": service.cost_execution_schedule}
            operation = next((operation for suffix, operation in operations.items()
                              if request.url.path.endswith(suffix)), service.command)
            return JSONResponse(await asyncio.to_thread(operation, **payload))
        except InventoryError as exc:
            conflict = exc.code in {"REVISION_CONFLICT", "TRANSACTION_BUSY", "INSUFFICIENT_STOCK",
                                    "VEHICLE_COMMITTED", "STALE_MANIFEST", "COMPUTE_BUSY", "LOOP_BUSY",
                                    "STALE_COST_SNAPSHOT", "RESOURCE_RESERVATION_CONFLICT",
                                    "RESOURCE_RELEASE_UNCONFIRMED"}
            return JSONResponse({"code": exc.code, "error": str(exc)}, status_code=409 if conflict else 400)
        except (ValueError, KeyError, TypeError) as exc:
            return JSONResponse({"code": "INVALID_REQUEST", "error": str(exc)}, status_code=400)

    return [Route("/inventory", endpoint), Route("/inventory/replay", endpoint),
            Route("/inventory/initialize", endpoint, methods=["POST"]),
            Route("/inventory/commands", endpoint, methods=["POST"]),
            Route("/inventory/planning", endpoint, methods=["POST"]),
            Route("/inventory/cost/advice", endpoint, methods=["POST"]),
            Route("/inventory/cost/accept", endpoint, methods=["POST"]),
            Route("/inventory/cost/feedback", endpoint, methods=["POST"]),
            Route("/inventory/cost/review", endpoint, methods=["POST"]),
            Route("/inventory/cost/loop/start", endpoint, methods=["POST"]),
            Route("/inventory/cost/loop/advance", endpoint, methods=["POST"]),
            Route("/inventory/cost/execution/schedule", endpoint, methods=["POST"])]
