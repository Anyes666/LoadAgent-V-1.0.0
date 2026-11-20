"""Simulation workbench API with explicit source and runtime identity."""

from pathlib import Path
import argparse
import hashlib
import json
import os
import sys

CODE = Path(__file__).resolve().parents[3]
if str(CODE) not in sys.path:
    sys.path.insert(0, str(CODE))


def create_app(candidate_root, *, instance_id="", llm_config=None, source_root=None, port=8522):
    from contextlib import asynccontextmanager
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from src.loadagent.presentation.calendar_service import create_calendar_app

    root = Path(candidate_root).resolve()
    expected = Path(source_root).resolve() if source_root is not None else root / "code"
    if expected != CODE.resolve() or not (root / "baseline-manifest.json").is_file():
        raise ValueError("candidate_root_identity_invalid")
    if source_root is not None:
        identity = json.loads((root / "baseline-manifest.json").read_text("utf-8"))
        if identity.get("schema") != "loadagent-source-runtime-v1" or identity.get(
            "source_root"
        ) != str(CODE):
            raise ValueError("source_runtime_identity_invalid")
    from src.loadagent.application.simulation.precompute_runtime import CandidateTasks
    from src.loadagent.presentation.precompute_service import routes

    tasks = CandidateTasks(root, code_root=source_root)
    from src.loadagent.infrastructure.persistence.warehouse_config import WarehouseConfigStore

    warehouse_config = WarehouseConfigStore(root)
    from src.loadagent.infrastructure.persistence.saved_history import SavedHistory

    saved_history = SavedHistory(root)
    tasks.store.saved_history = saved_history
    model_config = dict(llm_config or {"enabled": False})
    app = create_calendar_app(
        root / "state/realtime",
        output_root=root / "state/realtime/exports",
        llm_config=model_config,
        candidate_tasks=tasks,
        saved_history=saved_history,
    )
    if source_root is not None:
        initialized = root / "source-runtime-initialized.json"
        if not initialized.exists():
            history = tasks.calendar_manager.history_store
            if not history.path.exists():
                if any((root / "state/realtime").rglob("*.json")):
                    raise ValueError("实时计划已存在但历史库缺失，禁止作为全新运行初始化。")
                history.initialize_empty()
            initialized.write_text(
                '{"schema":"loadagent-source-runtime-initialized-v1"}\n', "utf-8"
            )
    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        tasks.start()
        try:
            async with original_lifespan(app):
                yield
        finally:
            tasks.close()

    app.router.lifespan_context = lifespan
    app.state.candidate_tasks = tasks
    app.state.saved_history = saved_history
    from src.loadagent.presentation.saved_history_routes import routes as saved_routes

    app.routes.extend(saved_routes(saved_history, tasks, app.state.manager))
    app.routes.extend(routes(tasks, llm_config=model_config, warehouse_config=warehouse_config))
    from src.loadagent.application.inventory import InventoryApplication
    from src.loadagent.presentation.inventory_service import routes as inventory_routes

    inventory = InventoryApplication(root / "state/inventory", compute_store=tasks.store)
    app.state.inventory = inventory
    app.routes.extend(inventory_routes(inventory))
    original_health = next(route.endpoint for route in app.routes if route.path == "/healthz")

    async def health(request):
        response = await original_health(request)
        data = json.loads(response.body)
        data.update(
            candidate_service="loadagent-dual-entry-candidate",
            candidate_root=str(root),
            instance_id=instance_id,
            baseline_sha256=hashlib.sha256(
                (root / "baseline-manifest.json").read_bytes()
            ).hexdigest(),
            execution_scope="SIMULATION",
            service_port=port,
            history_policy="EXPLICIT_SAVE_ONLY",
            history_database=str(saved_history.path),
            candidate_contract="dual-entry-candidate-v1",
        )
        from src.loadagent.application.simulation.precompute_driver import LIMITS

        limits = json.loads((root / "baseline-manifest.json").read_text("utf-8"))["limits"]
        limits.update(LIMITS, generator_vehicles=1)
        limits.update(generator_vehicles_scope="SMALL_EXAMPLE_ONLY", enterprise_vehicle_count=None)
        data["mode_storage"] = {
            "realtime": {
                "root": str(root / "state/realtime"),
                "exports": str(root / "state/realtime/exports"),
            },
            "precompute": {
                "root": str(root / "state/precompute"),
                "archives": str(root / "state/precompute/archives"),
            },
            "shared_compute_slots": 1,
        }
        data.update(
            compute_lease=tasks.store.lease(),
            candidate_limits=limits,
            precompute_time_reference="enterprise-warehouse-arrival-minute-v1",
            precompute_default_generation_mode="enterprise_history",
            precompute_demand_reference="enterprise-order-reference-v2",
            precompute_enterprise_compute_admission="EXPLICIT_UNIFORM_CARTON_SIMULATION_V1",
            realtime_observation_seconds=14400,
        )
        from src.loadagent.application.simulation.enterprise_simulation import (
            CONTRACT,
            PROFILE,
            MAX_ROWS,
            MAX_PIECES,
        )

        data["enterprise_simulation"] = {
            "contract": CONTRACT,
            "profile": PROFILE,
            "limits": {
                "orders": MAX_ROWS,
                "known_physical_pieces": MAX_PIECES,
                "lanes": 128,
                "hours": 648,
            },
            "compute_seconds": 180,
            "rss_bytes": 1024**3,
            "archive_seconds": 5,
            "archive_bytes": 64 * 1024**2,
            "scope": "UNIFORM_CARTON_SIMULATION_NOT_HETEROGENEOUS_OR_FIELD_PROOF",
        }
        return JSONResponse(data)

    app.routes[0] = Route("/healthz", health)
    return app


def main():
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-root", required=True)
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--port", type=int, default=8522)
    parser.add_argument("--instance-id", required=True)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    uvicorn.run(
        create_app(
            args.candidate_root,
            instance_id=args.instance_id,
            source_root=args.source_root,
            port=args.port,
        ),
        host="127.0.0.1",
        port=args.port,
        workers=1,
    )


if __name__ == "__main__":
    main()
