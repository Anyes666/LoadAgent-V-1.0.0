"""Local candidate plan-precompute API, persistent jobs and immutable read-only replay."""

import asyncio
import base64
from datetime import timedelta
from functools import lru_cache
import json
import logging
import os
from pathlib import Path

from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from src.loadagent.infrastructure.persistence.precompute_jobs import JobConflict

MAX_REQUEST = 6 * 1024 * 1024


def routes(tasks, *, llm_config=None, warehouse_config=None):
    model_config = dict(llm_config or {"enabled": False})

    def current_warehouse():
        if warehouse_config is not None:
            return warehouse_config.load()
        from src.loadagent.domain.fixed_warehouse import default_profile, revision

        p = default_profile()
        return {**p, "revision": revision(p)}

    async def warehouse(request):
        try:
            if request.method == "GET":
                return JSONResponse(current_warehouse())
            if warehouse_config is None:
                raise ValueError("仓库配置存储不可用")
            obj = await body(request)
            return JSONResponse(warehouse_config.save(obj["config"], obj.get("expected_revision")))
        except (ValueError, KeyError, TypeError) as exc:
            return error(exc)

    async def template(request):
        from src.loadagent.application.realtime.calendar_plan import template_xlsx, read_plan

        if request.query_params.get("mode") in {"orders", "dynamic_fleet"}:
            from src.loadagent.application.simulation.warehouse_order_plan import (
                order_template,
                read_orders,
                dynamic_fleet_template,
                read_dynamic_fleet,
            )

            config = current_warehouse()
            dynamic = request.query_params.get("mode") == "dynamic_fleet"
            data = await asyncio.to_thread(dynamic_fleet_template if dynamic else order_template, config)
            reader = read_dynamic_fleet if dynamic else read_orders
            filename = "warehouse-dynamic-fleet" if dynamic else "warehouse-orders"
            if request.url.path.endswith(".json"):
                return JSONResponse(
                    reader(data, "template.xlsx", config),
                    headers={"Content-Disposition": f'attachment; filename="{filename}.json"'},
                )
            return Response(
                data,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'},
            )
        data = await asyncio.to_thread(template_xlsx, simulation=True)
        if request.url.path.endswith(".json"):
            return JSONResponse(
                read_plan(data, "template.xlsx"),
                headers={
                    "Content-Disposition": 'attachment; filename="simulation-plan-template.json"'
                },
            )
        return Response(
            data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="simulation-plan-template.xlsx"'},
        )

    async def body(request):
        size = request.headers.get("content-length")
        if size and int(size) > MAX_REQUEST:
            raise ValueError("请求超过候选输入上限")
        raw = await request.body()
        if len(raw) > MAX_REQUEST:
            raise ValueError("请求超过候选输入上限")
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("请求必须为JSON对象")
        return obj

    def error(exc):
        return JSONResponse(
            {"error": str(exc)}, status_code=409 if isinstance(exc, JobConflict) else 400
        )

    async def preview(request):
        try:
            from src.loadagent.application.realtime.calendar_plan import read_plan, timestamp
            from src.loadagent.application.simulation.precompute_driver import validate_support

            obj = await body(request)
            data = base64.b64decode(obj["base64"], validate=True)
            if len(data) > 4 * 1024 * 1024:
                raise ValueError("输入文件超过4MiB，未解析")
            if obj.get("mode") == "enterprise_arrival_preview":
                from src.loadagent.application.simulation.enterprise_order_preview import preview_orders

                result = await asyncio.to_thread(
                    preview_orders, data, obj["filename"], current_warehouse(),
                    dataset_id=obj.get("dataset_id"), batch_id=obj.get("batch_id"),
                )
                return JSONResponse(result)
            if obj.get("mode") in {"warehouse_orders", "warehouse_dynamic_fleet"}:
                from src.loadagent.application.simulation.warehouse_order_plan import read_orders, read_dynamic_fleet

                config = current_warehouse()
                dynamic = obj.get("mode") == "warehouse_dynamic_fleet"
                plan = await asyncio.to_thread(read_dynamic_fleet if dynamic else read_orders, data, obj["filename"], config)
                start = min(timestamp(e["at"]) for e in plan["events"])
                end = max(timestamp(e["at"]) for e in plan["events"]) + timedelta(hours=1)
                _, summary = validate_support(plan, start, end, input_bytes=len(data))
                return JSONResponse(
                    {
                        "plan": plan,
                        "start": start.isoformat(),
                        "end": end.isoformat(),
                        "summary": summary,
                        "last_input_at": max(e["at"] for e in plan["events"]),
                        "warehouse_profile": config,
                        "requires_observation_end_confirmation": True,
                        "warnings": [
                            "仅使用导入车辆，按原定时刻到场；不叠加仓库初始车池。尺寸载重按导入规格，费用沿用参考车型模拟参数。"
                            if dynamic else "只接收经营专线订单；使用当前仓库的固定初始车池，不自动补车。"
                        ],
                    }
                )
            if obj["filename"].lower().endswith(".json"):
                raw = json.loads(data)
                if (
                    isinstance(raw, dict)
                    and raw.get("contract_version") == "loadagent-enterprise-simulation-plan-v1"
                ):
                    from src.loadagent.application.simulation.enterprise_simulation import validate

                    _, summary = await asyncio.to_thread(
                        validate, raw, raw["start"], raw["end"], verify_source=True
                    )
                    return JSONResponse(
                        {
                            "plan": raw,
                            "start": raw["start"],
                            "end": raw["end"],
                            "summary": summary,
                            "enterprise_simulation": True,
                            "warnings": [
                                "已核对完整企业窗口；箱规与车池为明确仿真参数，缺数量订单隔离保留。"
                            ],
                        }
                    )
            plan = await asyncio.to_thread(read_plan, data, obj["filename"])
            start = min(timestamp(e["at"]) for e in plan["events"])
            end = max(timestamp(e["at"]) for e in plan["events"])
            validate_support(
                plan, start, max(end, start + timedelta(seconds=1)), input_bytes=len(data)
            )
            return JSONResponse(
                {
                    "plan": plan,
                    "start": start.isoformat(),
                    "last_input_at": end.isoformat(),
                    "input_bytes": len(data),
                    "requires_observation_end_confirmation": True,
                }
            )
        except (ValueError, KeyError, TypeError) as exc:
            return error(exc)

    async def generate(request):
        try:
            from src.loadagent.application.simulation.precompute_generation import generate_plan

            obj = await body(request)
            if obj.get("mode") == "warehouse_orders":
                obj["warehouse_profile"] = current_warehouse()
            result = await asyncio.to_thread(generate_plan, **obj)
            return JSONResponse(result)
        except (ValueError, KeyError, TypeError) as exc:
            return error(exc)

    async def jobs(request):
        if request.method == "GET":
            rows = tasks.store.catalog()
            history = getattr(tasks.store, "saved_history", None)
            if history is not None:
                known = {r["job_id"] for r in rows}
                rows += [
                    r["metadata"]
                    for r in history.catalog()
                    if r["kind"] == "replay" and r["source_id"] not in known
                ]
            return JSONResponse(rows)
        try:
            obj = await body(request)
            if (
                obj.get("plan", {}).get("generation", {}).get("kind")
                in {"SYNTHETIC_FIXED_WAREHOUSE_V1", "IMPORTED_WAREHOUSE_FLEET_V1"}
            ):
                if (
                    obj["plan"]["generation"].get("warehouse_revision")
                    != current_warehouse()["revision"]
                ):
                    raise ValueError("仓库配置已更新，请重新生成或上传计划并核对，不使用旧配置提交")
            row = await asyncio.to_thread(
                tasks.submit,
                obj["plan"],
                start=obj["start"],
                end=obj["end"],
                request_key=obj["request_key"],
                version_label=obj.get("version_label", ""),
                input_origin=obj.get("input_origin", "import"),
                seed=obj.get("seed"),
            )
            return JSONResponse(row, status_code=201)
        except (ValueError, KeyError, TypeError) as exc:
            return error(exc)

    async def job(request):
        try:
            identity = request.path_params["job_id"]
            if request.method == "GET":
                row = tasks.store.get(identity)
                metrics = tasks.store.root / "work" / (identity + "-metrics.json")
                if metrics.is_file():
                    row["worker_metrics"] = json.loads(metrics.read_text("utf-8"))
                return JSONResponse(row)
            action = (await body(request))["action"]
            if action == "start":
                return JSONResponse(await asyncio.to_thread(tasks.launch, identity))
            if action == "cancel":
                return JSONResponse(await asyncio.to_thread(tasks.cancel, identity))
            raise ValueError("仅支持start/cancel，不支持续算")
        except (ValueError, KeyError, TypeError) as exc:
            return error(exc)

    async def saved_input(request):
        try:
            return JSONResponse(
                await asyncio.to_thread(tasks.saved_input, request.path_params["job_id"])
            )
        except (ValueError, KeyError, TypeError, OSError) as exc:
            return error(exc)

    async def reports(request):
        try:
            from src.loadagent.exports.precompute_reports import export_precompute_reports

            job_id = request.path_params["job_id"]
            obj = await body(request)
            data, filename, metadata = await asyncio.to_thread(
                export_precompute_reports,
                tasks,
                job_id,
                expected_status=obj["status"],
                expected_fingerprint=obj.get("artifact_fingerprint"),
            )
            return JSONResponse(
                {
                    "filename": filename,
                    "mime": "application/zip",
                    "base64": base64.b64encode(data).decode("ascii"),
                    "bytes": len(data),
                    **metadata,
                }
            )
        except (ValueError, KeyError, TypeError, OSError) as exc:
            return error(exc)
        except Exception:
            logging.getLogger(__name__).exception("precompute_report_export_failed")
            return JSONResponse(
                {"error": "报告生成失败，未提供部分下载；请检查后台日志后重试。"}, status_code=500
            )

    @lru_cache(maxsize=2)
    def reader(directory, fingerprint):
        manifest = json.loads((Path(directory) / "manifest.json").read_text("utf-8"))
        if manifest.get("contract") == "loadagent-enterprise-simulation-replay-v1":
            from src.loadagent.application.simulation.enterprise_simulation_replay import (
                EnterpriseReplayReader,
            )

            return EnterpriseReplayReader(directory)
        from src.loadagent.application.simulation.precompute_replay import ReplayReader

        return ReplayReader(directory)

    async def replay(request):
        try:
            identity = request.path_params["job_id"]
            directory = tasks.replay_directory(identity)
            # Immutable reader identity is always matched against durable publication metadata.
            row = tasks.store.get(identity)
            value = await asyncio.to_thread(reader, str(directory), row["artifact_fingerprint"])
            at = request.query_params.get("at")
            if (
                value.manifest.get("contract") == "loadagent-enterprise-simulation-replay-v1"
                and value.manifest["run_id"] != row["run_id"]
            ):
                raise ValueError("回放归档与任务运行身份不一致")
            mode = request.query_params.get("mode")
            if mode == "index":
                packet = await asyncio.to_thread(
                    value.index, artifact_fingerprint=row["artifact_fingerprint"]
                )
            elif mode == "segment":
                if request.query_params.get("artifact_fingerprint") != row["artifact_fingerprint"]:
                    raise ValueError("帧段归档身份不匹配")
                packet = await asyncio.to_thread(
                    value.segment,
                    first_seq=int(request.query_params["first_seq"]),
                    request_id=int(request.query_params["request_id"]),
                    artifact_fingerprint=row["artifact_fingerprint"],
                )
            elif mode is not None:
                raise ValueError("不支持的回放传输版本")
            elif at:
                extra = {}
                if value.manifest.get("contract") == "loadagent-enterprise-simulation-replay-v1":
                    extra = {
                        "lane": request.query_params.get("lane"),
                        "vehicle_id": request.query_params.get("vehicle_id"),
                        "page": int(request.query_params.get("page", 0)),
                        "warehouse": request.query_params.get("warehouse") == "1",
                    }
                packet = await asyncio.to_thread(
                    value.at, at, request_id=int(request.query_params.get("request_id", 0)), **extra
                )
            else:
                packet = await asyncio.to_thread(value.transport, loading_attention=True)
            packet["artifact_fingerprint"] = row["artifact_fingerprint"]
            origin = request.headers.get("origin")
            allowed = os.environ.get(
                "LOADAGENT_REPLAY_UI_ORIGIN", "http://127.0.0.1:8521,http://localhost:8521"
            ).split(",")
            headers = (
                {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
                if origin in allowed
                else {}
            )
            return JSONResponse(packet, headers=headers)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            return error(exc)

    async def agent(request):
        from src.loadagent.presentation.loading_agent_routes import (
            validate_agent_request,
            answer_evidence,
        )
        from src.loadagent.application.explanation.replay_adapter import replay_risk_view

        try:
            obj = validate_agent_request(await body(request))
            identity = request.path_params["job_id"]
            directory = tasks.replay_directory(identity)
            row = tasks.store.get(identity)
            if obj.get("artifact_fingerprint") != row["artifact_fingerprint"]:
                raise ValueError("replay_agent_artifact_mismatch")
            value = await asyncio.to_thread(reader, str(directory), row["artifact_fingerprint"])
            temporal = obj.get("temporal_scope", "current")
            if value.manifest.get("contract") == "loadagent-enterprise-simulation-replay-v1":
                raise ValueError("整批统一包装仿真请查看容量台账；不提供异构装载Agent证据")
            at = value.manifest["end"] if temporal == "terminal" else obj["at"]
            frame = await asyncio.to_thread(value.at, at)
            risks = replay_risk_view(frame, row["run_id"])
            if temporal != "terminal" and risks["fingerprint"] != obj.get("risk_fingerprint"):
                raise ValueError("replay_agent_prefix_mismatch")
            evidence = await asyncio.to_thread(
                value.agent_evidence,
                at,
                job_id=identity,
                artifact_fingerprint=row["artifact_fingerprint"],
                vehicle_id=obj.get("vehicle_id"),
                temporal_scope=temporal,
            )
            result = await asyncio.to_thread(answer_evidence, evidence, obj, model_config)
            result["source_risk_fingerprint"] = risks["fingerprint"]
            result["stale"] = False
            return JSONResponse(result)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            return error(exc)

    return [
        Route("/warehouse/config", warehouse, methods=["GET", "POST"]),
        Route("/precompute/template.xlsx", template),
        Route("/precompute/template.json", template),
        Route("/precompute/parse", preview, methods=["POST"]),
        Route("/precompute/generate", generate, methods=["POST"]),
        Route("/precompute/jobs", jobs, methods=["GET", "POST"]),
        Route("/precompute/jobs/{job_id}", job, methods=["GET", "POST"]),
        Route("/precompute/jobs/{job_id}/input", saved_input),
        Route("/precompute/jobs/{job_id}/reports", reports, methods=["POST"]),
        Route("/precompute/jobs/{job_id}/replay", replay),
        Route("/precompute/jobs/{job_id}/agent", agent, methods=["POST"]),
    ]
