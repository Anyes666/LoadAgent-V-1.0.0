"""Real benchmark-backed demo scenarios for the Phase 4 console."""

from __future__ import annotations

import json
from pathlib import Path

from src.loadagent.infrastructure.artifact_paths import resolve_artifact
from src.loadagent.application.operator_application import run_operator_workflow


ROOT = Path(__file__).resolve().parents[3]


class UnavailableExplanationProvider:
    def render(self, evidence_pack: dict) -> dict:
        raise TimeoutError("offline demo provider unavailable")


def load_demo_manifest() -> dict:
    manifest = resolve_artifact("benchmark/operator_console/phase4_demo_manifest.json")
    return json.loads(manifest.read_text(encoding="utf-8"))


def demo_specs() -> list[dict]:
    return sorted(load_demo_manifest()["scenarios"], key=lambda item: item["case_id"])


def demo_case_inputs(case_id: str) -> dict:
    spec = next((item for item in demo_specs() if item["case_id"] == case_id), None)
    if spec is None:
        raise ValueError("unknown_demo_case")
    cargo_path = resolve_artifact(spec["cargo"])
    vehicle_path = resolve_artifact(spec["vehicles"])
    return {
        "cargo_bytes": cargo_path.read_bytes(),
        "vehicle_bytes": vehicle_path.read_bytes(),
        "cargo_name": cargo_path.name,
        "vehicle_name": vehicle_path.name,
        "effective_config": dict(spec["config"]),
        "source_type": "DEMO",
        "reason": f"DEMO_{case_id}",
    }


def run_demo_case(case_id: str, audience: str = "dispatcher") -> dict:
    spec = next((item for item in demo_specs() if item["case_id"] == case_id), None)
    if spec is None:
        raise ValueError("unknown_demo_case")
    inputs = demo_case_inputs(case_id)
    diagnoses = None
    if spec.get("diagnostic_case"):
        from scripts.research.run_bottleneck_benchmark import run_scenario

        actual = run_scenario(spec["diagnostic_case"])["actual"]
        diagnoses = {row["cargo_id"]: row for row in actual.get("diagnoses", [])}
    provider = UnavailableExplanationProvider() if spec.get("provider_failure") else None
    result = run_operator_workflow(
        inputs["cargo_bytes"],
        inputs["vehicle_bytes"],
        inputs["cargo_name"],
        inputs["vehicle_name"],
        config=spec["config"],
        audience=audience,
        provider=provider,
        diagnoses=diagnoses,
    )
    result["case_id"] = case_id
    result["label"] = spec["label"]
    return result
