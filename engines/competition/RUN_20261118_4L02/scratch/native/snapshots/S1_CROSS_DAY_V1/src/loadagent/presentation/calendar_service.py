"""Local-only API for the calendar sender window; independent of Streamlit reruns."""

from contextlib import asynccontextmanager
import asyncio
import base64
from pathlib import Path
from collections import OrderedDict
import json
import logging
from zipfile import BadZipFile

from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from src.loadagent.application.realtime.calendar_plan import (
    read_plan,
    normalize_plan,
    template_xlsx,
    timestamp,
)
from src.loadagent.application.realtime.calendar_runtime import CalendarManager
from src.loadagent.presentation.calendar_projection import calendar_projection


def create_calendar_app(
    root,
    manager=None,
    *,
    output_root=None,
    llm_config=None,
    candidate_tasks=None,
    saved_history=None,
):
    frozen = OrderedDict()
    evidence_cache = OrderedDict()
    daily_export_lock = asyncio.Lock()
    project_root = Path(__file__).resolve().parents[3]
    config = json.loads((project_root / "config.json").read_text(encoding="utf-8"))
    if manager is None:
        from src.loadagent.application.realtime.rolling_shadow_service import (
            build_realtime_shadow_service,
        )

        shadow_service = build_realtime_shadow_service(config.get("rolling_dispatch_v1"))
        manager = CalendarManager(root, shadow_advisor=shadow_service)
    if candidate_tasks is not None:
        candidate_tasks.calendar_manager = manager
    from src.loadagent.infrastructure.delivery_paths import resolve_delivery_output_root

    report_root = output_root or resolve_delivery_output_root(config, project_root=project_root)
    explanation_config = config.get("llm", {}) if llm_config is None else llm_config

    @asynccontextmanager
    async def lifespan(app):
        await asyncio.to_thread(manager.start, background_restore=True)
        try:
            yield
        finally:
            await asyncio.to_thread(manager.close)

    async def health(request):
        return JSONResponse(
            {
                "status": "ok",
                "service": "loadagent-calendar",
                "evidence_contract": "loadagent-calendar-evidence-v1",
                "read_views": ["context", "sender", "scene"],
                "server_now": manager.now().isoformat(),
                "recovery": manager.recovery_state(),
            }
        )

    async def generate(request):
        from src.loadagent.application.realtime.calendar_generation import generate_plan

        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) - {
                "duration_hours",
                "vehicles_per_day",
                "seed",
                "operations",
            }:
                raise ValueError(
                    "只允许模拟时长、日均车辆数、随机种子和仿真作业时长；开始时间由后台确定"
                )
            now = manager.now()
            if candidate_tasks is not None:
                from src.loadagent.application.realtime.calendar_generation import (
                    validate_parameters,
                )

                if (
                    not 0.5 <= body.get("duration_hours", 1) <= 4
                    or validate_parameters(
                        body.get("duration_hours", 1), body.get("vehicles_per_day", 1)
                    )
                    != 1
                ):
                    raise ValueError("候选实时生成仅1车、0.5—4小时；未截断计划")
            result = await asyncio.to_thread(generate_plan, now=now, **body)
            if candidate_tasks is not None:
                validate_candidate_plan(result["plan"])
            return JSONResponse(result)
        except (ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def template(request):
        data = await asyncio.to_thread(template_xlsx, business=True)
        return Response(
            data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )

    def validate_candidate_plan(plan):
        if candidate_tasks is not None:
            from datetime import timedelta
            from src.loadagent.application.simulation.precompute_driver import validate_support

            times = [timestamp(e["at"]) for e in plan["events"]]
            start, end = min(times), max(times)
            validate_support(plan, start, max(end, start + timedelta(seconds=1)))

    async def parse(request):
        body = await request.json()
        try:
            plan = await asyncio.to_thread(
                read_plan, base64.b64decode(body["base64"], validate=True), body["filename"]
            )
            validate_candidate_plan(plan)
            now = manager.now()
            return JSONResponse(
                {
                    "plan": plan,
                    "server_now": now.isoformat(),
                    "past_count": sum(timestamp(e["at"]) < now for e in plan["events"]),
                }
            )
        except (ValueError, KeyError, TypeError, BadZipFile) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    from src.loadagent.application.calendar_history import replay_prefix, sequence_at
    from src.loadagent.infrastructure.persistence.calendar_history import (
        CalendarHistoryError,
        CalendarHistoryRepository,
    )

    async def history_catalog(request):
        try:
            history_path = (
                saved_history.path if saved_history is not None else manager.history_store.path
            )
            rows = await asyncio.to_thread(CalendarHistoryRepository(history_path).catalog)
            return JSONResponse({"contract_version": "loadagent-calendar-history-v1", "runs": rows})
        except CalendarHistoryError as exc:
            return JSONResponse({"code": "HISTORY_UNAVAILABLE", "error": str(exc)}, status_code=409)

    async def history_run(request):
        try:
            params = request.query_params
            if set(params) - {"business_date", "seq", "at"} or "seq" in params and "at" in params:
                raise CalendarHistoryError("历史查询参数无效，未自动改用最新状态。")
            saved = await asyncio.to_thread(
                CalendarHistoryRepository(
                    saved_history.path if saved_history is not None else manager.history_store.path
                ).load,
                request.path_params["run_id"],
            )
            day = params.get("business_date")
            if day is None:
                raise CalendarHistoryError("历史查询必须明确指定业务日期。")
            if "at" in params:
                seq = sequence_at(saved, params["at"])
            elif "seq" in params:
                seq = int(params["seq"])
            else:
                seq = len(saved.observations)
            return JSONResponse(
                {"metadata": saved.metadata, "view": replay_prefix(saved, seq, day)}
            )
        except (CalendarHistoryError, ValueError, TypeError) as exc:
            return JSONResponse(
                {"code": "HISTORY_REPLAY_BLOCKED", "error": str(exc)}, status_code=409
            )

    async def runs(request):
        if request.method == "GET":
            return JSONResponse(manager.catalog())
        body = await request.json()
        try:
            plan = normalize_plan(body["plan"])
            validate_candidate_plan(plan)
            past = any(timestamp(e["at"]) < manager.now() for e in plan["events"])
            if past and body.get("acknowledge_past") is not True:
                return JSONResponse(
                    {"error": "存在过去日期/时间。请确认这些项只标为错过、不会补发。"},
                    status_code=409,
                )
            run = await asyncio.to_thread(
                manager.submit,
                plan,
                new_version=body.get("new_version", False),
                request_id=body.get("request_id"),
                version_label=body.get("version_label", ""),
            )
            return JSONResponse(run.snapshot(), status_code=201)
        except CalendarHistoryError as exc:
            status = 409 if any(word in str(exc) for word in ("冲突", "绑定", "不一致")) else 503
            return JSONResponse(
                {"code": "HISTORY_REGISTRATION_FAILED", "error": str(exc)}, status_code=status
            )
        except (ValueError, KeyError, TypeError, BadZipFile) as exc:
            status = 409 if str(exc).startswith("calendar_run_recover") else 400
            return JSONResponse({"error": str(exc)}, status_code=status)

    def recovering_response(run_id):
        if any(row["run_id"] == run_id for row in manager.recovery_state()["runs"]):
            return JSONResponse(
                {
                    "code": "RUN_RECOVERING",
                    "error": "历史运行正在恢复，尚不能查看当前证据或开启发射",
                    "run_id": run_id,
                },
                status_code=503,
                headers={"Retry-After": "2"},
            )
        return None

    async def run_route(request):
        pending = recovering_response(request.path_params["run_id"])
        if pending is not None:
            return pending
        run = manager.runs.get(request.path_params["run_id"])
        if not run:
            return JSONResponse({"error": "运行不存在"}, status_code=404)
        if request.method == "POST":
            try:
                body = await request.json()
                if candidate_tasks is None:
                    return JSONResponse(await asyncio.to_thread(run.control, body["action"]))
                from src.loadagent.infrastructure.persistence.precompute_jobs import JobConflict

                with candidate_tasks._lock:
                    if body["action"] == "start":
                        candidate_tasks.store.claim_realtime(
                            run.run_id, {"backend": candidate_tasks.backend}
                        )
                    try:
                        snapshot = await asyncio.to_thread(run.control, body["action"])
                    except BaseException:
                        if body["action"] == "start":
                            candidate_tasks.store.release_realtime(run.run_id)
                        raise
                    if body["action"] == "pause":
                        active = any(
                            v["state"] in {"LOADING", "LOADED"}
                            for v in snapshot["operations"]["vehicles"]
                        )
                        if not active and not any(
                            r["status"] == "QUEUED" for r in snapshot["rows"]
                        ):
                            candidate_tasks.store.release_realtime(run.run_id)
                    return JSONResponse(snapshot)
            except (ValueError, KeyError) as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
        try:
            view = request.query_params.get("view")
            return await asyncio.to_thread(lambda: JSONResponse(run.snapshot(view=view)))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def projection(request):
        pending = recovering_response(request.path_params["run_id"])
        if pending is not None:
            return pending
        run = manager.runs.get(request.path_params["run_id"])
        if not run:
            return JSONResponse({"error": "运行不存在"}, status_code=404)

        def project():
            snapshot = run.snapshot()
            data = calendar_projection(snapshot)
            from src.loadagent.presentation.loading_agent_routes import enrich_loading_projection

            enrich_loading_projection(snapshot, data)
            return JSONResponse(
                {"server_now": snapshot["server_now"], "seq": snapshot["seq"], **data}
            )

        return await asyncio.to_thread(project)

    async def evidence_route(request):
        pending = recovering_response(request.path_params["run_id"])
        if pending is not None:
            return pending
        from src.loadagent.application.realtime.calendar_evidence import build_calendar_evidence

        run = manager.runs.get(request.path_params["run_id"])
        if not run:
            return JSONResponse({"error": "运行不存在"}, status_code=404)
        try:
            vehicle_id = request.query_params.get("vehicle_id") or None
            context = (run.run_id, vehicle_id)
            token = run.read_token()
            cached = evidence_cache.get(context)
            if cached is not None and cached[0] == token:
                # Facts are identical; only observation metadata follows the live clock.
                evidence = {**cached[1], "observed_at": run.now().isoformat()}
                response = await asyncio.to_thread(JSONResponse, evidence)
                if evidence_cache.get(context) is cached:
                    evidence_cache.move_to_end(context)
            else:

                def freeze():
                    snapshot = run.snapshot()
                    evidence = build_calendar_evidence(
                        snapshot,
                        calendar_projection(snapshot),
                        vehicle_id=vehicle_id,
                    )
                    from src.loadagent.application.explanation.loading_risks import (
                        build_loading_risk_view,
                    )

                    evidence["loading_risks"] = build_loading_risk_view(
                        snapshot, calendar_projection(snapshot)["model"]
                    )
                    return evidence, JSONResponse(evidence)

                evidence, response = await asyncio.to_thread(freeze)
                if token == run.read_token():
                    evidence_cache[context] = (token, evidence)
                    evidence_cache.move_to_end(context)
                    while len(evidence_cache) > 4:
                        evidence_cache.popitem(last=False)
            key = (run.run_id, evidence["fingerprint"])
            frozen[key] = evidence
            frozen.move_to_end(key)
            while len(frozen) > 64:
                frozen.popitem(last=False)
            return response
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)

    async def daily_archive(request):
        if manager.recovery_state()["pending"]:
            return JSONResponse(
                {"error": "历史运行尚未恢复完成，不能生成不完整的全天归档"}, status_code=409
            )
        from src.loadagent.application.realtime.calendar_evidence import build_calendar_evidence
        from src.loadagent.exports.calendar_daily_archive import (
            archive_day,
            departed_on,
            write_daily_archive,
        )

        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) != {"date"}:
                raise ValueError("只允许归档日期date；保存目录由后台配置，不能从请求指定路径")
            day = archive_day(body["date"])
            if daily_export_lock.locked():
                return JSONResponse(
                    {"error": "已有日档正在生成，请等待完成后重试"}, status_code=409
                )
            async with daily_export_lock:
                if manager.failures:
                    raise ValueError("存在恢复失败运行，无法保证全天完整性；请先处理恢复错误")
                # Take each immutable run snapshot before any slow PDF work.
                snapshots = [run.snapshot() for run in list(manager.runs.values())]
                cutoff = manager.now()

                def export():
                    evidences = []
                    for snapshot in snapshots:
                        if snapshot.get("status") == "ERROR":
                            raise ValueError("存在异常运行，无法保证全天完整性")
                        if any(
                            departed_on(v, day, cutoff) for v in snapshot["operations"]["vehicles"]
                        ):
                            evidences.append(
                                build_calendar_evidence(snapshot, calendar_projection(snapshot))
                            )
                    return write_daily_archive(
                        evidences,
                        body["date"],
                        report_root,
                        captured_at=cutoff.isoformat(),
                        scanned_runs=[
                            {"run_id": s["run_id"], "observed_at": s["server_now"], "seq": s["seq"]}
                            for s in snapshots
                        ],
                    )

                result = await asyncio.to_thread(export)
                return JSONResponse(
                    {
                        "directory": result["directory"],
                        "manifest": result["manifest"],
                        "filename": result["filename"],
                        "sha256": result["sha256"],
                        "base64": base64.b64encode(result["data"]).decode("ascii"),
                    }
                )
        except (ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception:
            logging.getLogger(__name__).exception("Daily archive export failed")
            return JSONResponse(
                {"error": "日档生成失败，不提供不完整下载；请检查后台日志及EXPORT_FAILED.json"},
                status_code=500,
            )

    async def evidence_action(request):
        pending = recovering_response(request.path_params["run_id"])
        if pending is not None:
            return pending
        body = await request.json()
        evidence = frozen.get((request.path_params["run_id"], body.get("fingerprint")))
        if evidence is None or evidence["facts"]["vehicle_id"] != body.get("vehicle_id"):
            return JSONResponse(
                {"error": "证据已失效或运行/车辆不匹配，请刷新当前证据"}, status_code=409
            )
        if request.path_params["action"] == "reports":
            from src.loadagent.exports.calendar_reports import write_calendar_bundle

            try:
                result = await asyncio.to_thread(write_calendar_bundle, evidence, report_root)
                return JSONResponse(
                    {
                        "fingerprint": evidence["fingerprint"],
                        "manifest": result["manifest"],
                        "filename": "calendar-" + evidence["fingerprint"][:16] + ".zip",
                        "base64": base64.b64encode(result["data"]).decode("ascii"),
                    }
                )
            except Exception:
                logging.getLogger(__name__).exception("Calendar report export failed")
                return JSONResponse(
                    {
                        "error": "报告生成失败，未生成可下载报告；请检查后台日志与 EXPORT_FAILED.json"
                    },
                    status_code=500,
                )
        if request.path_params["action"] == "explanation":
            from src.loadagent.application.realtime.calendar_explanation import (
                explain_calendar_evidence,
            )

            provider = None
            unavailable = None
            if body.get("use_llm") is True:
                if explanation_config.get("enabled") is not True:
                    unavailable = "LLM_NOT_ENABLED"
                else:
                    from src.loadagent.integrations.llm.deepseek_answer_plan import (
                        DeepSeekExpressionPlanProvider,
                    )

                    provider = DeepSeekExpressionPlanProvider(
                        timeout_seconds=min(int(explanation_config.get("timeout_seconds", 20)), 30),
                        max_retries=0,
                        business_fact_access=False,
                    )
                    if not provider.available:
                        provider = None
                        unavailable = "LLM_NOT_CONFIGURED"
            result = await asyncio.to_thread(explain_calendar_evidence, evidence, provider=provider)
            if unavailable:
                result.update(mode="LOCAL_FALLBACK", error_type=unavailable)
            return JSONResponse(result)
        return JSONResponse({"error": "未知动作"}, status_code=404)

    app = Starlette(
        lifespan=lifespan,
        routes=[
            Route("/healthz", health),
            Route("/calendar/template.xlsx", template),
            Route("/calendar/generate", generate, methods=["POST"]),
            Route("/calendar/parse", parse, methods=["POST"]),
            Route("/calendar/daily-archive", daily_archive, methods=["POST"]),
            Route("/calendar/history", history_catalog),
            Route("/calendar/history/runs/{run_id}", history_run),
            Route("/calendar/runs", runs, methods=["GET", "POST"]),
            Route("/calendar/runs/{run_id}", run_route, methods=["GET", "POST"]),
            Route("/calendar/runs/{run_id}/projection", projection),
            Route("/calendar/runs/{run_id}/evidence", evidence_route),
            Route("/calendar/runs/{run_id}/{action}", evidence_action, methods=["POST"]),
        ],
    )
    from src.loadagent.presentation.loading_agent_routes import install_loading_agent_routes

    install_loading_agent_routes(app, manager, explanation_config)
    app.state.manager = manager
    return app
