"""LoadAgent public namespace without eager legacy initialization."""

from __future__ import annotations

from importlib import import_module


__version__ = "2.1.0"

_EXPORTS = {
    "CargoCategory": ("src.loadagent.legacy.models", "CargoCategory"),
    "CargoShape": ("src.loadagent.legacy.models", "CargoShape"),
    "LoadingPriority": ("src.loadagent.legacy.models", "LoadingPriority"),
    "RiskLevel": ("src.loadagent.legacy.models", "RiskLevel"),
    "CargoItem": ("src.loadagent.legacy.models", "CargoItem"),
    "Vehicle": ("src.loadagent.legacy.models", "Vehicle"),
    "VehicleLibrary": ("src.loadagent.legacy.models", "VehicleLibrary"),
    "LoadingRule": ("src.loadagent.legacy.models", "LoadingRule"),
    "Placement": ("src.loadagent.legacy.models", "Placement"),
    "RiskItem": ("src.loadagent.legacy.models", "RiskItem"),
    "LoadingPlan": ("src.loadagent.legacy.models", "LoadingPlan"),
    "VolumeEstimator": ("src.loadagent.legacy.rules", "VolumeEstimator"),
    "CargoDataStandardizer": ("src.loadagent.legacy.rules", "CargoDataStandardizer"),
    "ConflictResolver": ("src.loadagent.legacy.rules", "ConflictResolver"),
    "RuleEngine": ("src.loadagent.legacy.rules", "RuleEngine"),
    "BinPacking3D": ("src.loadagent.legacy.optimizer", "BinPacking3D"),
    "LoadingOptimizer": ("src.loadagent.legacy.optimizer", "LoadingOptimizer"),
    "LoadingAgent": ("src.loadagent.legacy.agent", "LoadingAgent"),
    "AutoAllocator": ("src.loadagent.legacy.auto_allocator", "AutoAllocator"),
    "LayerVisualizer": ("src.loadagent.legacy.visualization", "LayerVisualizer"),
    "PDFReportGenerator": ("src.loadagent.legacy.visualization", "PDFReportGenerator"),
    "run_benchmark": ("src.loadagent.legacy.benchmark", "run_benchmark"),
    "aabb_overlap": ("src.loadagent.domain.packing.collision", "aabb_overlap"),
    "boxes_collide": ("src.loadagent.domain.packing.collision", "boxes_collide"),
    "pack_cargo": ("src.loadagent.domain.packing.packing", "pack_cargo"),
    "ShelfCursor": ("src.loadagent.domain.packing.packing", "ShelfCursor"),
    "run_all_checks": ("src.loadagent.domain.rules.rule_engine", "run_all_checks"),
    "RULES_REGISTRY": ("src.loadagent.domain.rules.rule_engine", "RULES_REGISTRY"),
    "sort_cargo": ("src.loadagent.domain.packing.sorting", "sort_cargo"),
    "STRATEGIES": ("src.loadagent.domain.packing.sorting", "STRATEGIES"),
    "AlgorithmAdapter": ("src.loadagent.application.algorithm_adapter", "AlgorithmAdapter"),
    "MultiStartSolver": ("src.loadagent.domain.packing.multistart_solver", "MultiStartSolver"),
    "run_planning": ("src.loadagent.application.planner", "run_planning"),
}

__all__ = list(_EXPORTS)


def __getattr__(name: str):
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(target[0]), target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
