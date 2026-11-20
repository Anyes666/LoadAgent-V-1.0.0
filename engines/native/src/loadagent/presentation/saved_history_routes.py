"""Manual history actions share the existing local workbench API."""

import asyncio
from starlette.responses import JSONResponse
from starlette.routing import Route


def routes(history, tasks, manager):
    async def catalog(request):
        return JSONResponse(
            {"items": await asyncio.to_thread(history.catalog), "policy": "EXPLICIT_SAVE_ONLY"}
        )

    async def save(request):
        try:
            if int(request.headers.get("content-length", "0")) > 4096:
                raise ValueError("保存请求过大")
            obj = await request.json()
            kind = obj["kind"]
            identity = obj["source_id"]
            if kind == "replay":
                row = tasks.store.get(identity)
                result = await asyncio.to_thread(
                    history.save_job,
                    row,
                    tasks.replay_directory(identity),
                    obj.get("artifact_fingerprint"),
                )
            elif kind == "live":
                result = await asyncio.to_thread(
                    history.save_live, manager.history_store.path, identity
                )
            else:
                raise ValueError("历史来源类型无效")
            return JSONResponse(result)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    return [Route("/history", catalog), Route("/history/save", save, methods=["POST"])]
