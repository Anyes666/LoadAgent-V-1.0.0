"""Resolve immutable research and benchmark artifacts outside the checkout."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4


PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Frozen manifests retain their logical identities. This map changes storage,
# never the bytes, hashes, or meaning recorded in those manifests.
RELOCATIONS = {
    "research/linyi_synthetic_v1": "data/research-fixtures/linyi_synthetic_v1",
    "research/trade_logistics_commercial_loading_v1": "data/research-fixtures/trade_logistics_commercial_loading_v1",
    "benchmark": "data/benchmark/frozen",
    "research": "artifacts/research-history/20261011/evidence",
    "deliverables": "artifacts/delivery-history/20261011/materials",
    "results": "artifacts/research-history/20261011/results",
    "runs": "artifacts/research-history/20261011/runs",
    "reports": "docs/archive/reports",
}


def artifact_root() -> Path:
    configured = str(os.environ.get("LOADAGENT_ARTIFACT_ROOT") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    project_artifacts = PROJECT_ROOT / "LoadAgent_Artifacts"
    if project_artifacts.is_dir():
        return project_artifacts
    sibling_artifacts = PROJECT_ROOT.parent / "LoadAgent_Artifacts"
    return sibling_artifacts if sibling_artifacts.is_dir() else PROJECT_ROOT


def resolve_artifact(relative: str | Path) -> Path:
    path = Path(relative)
    if path.is_absolute():
        return path
    if ".." in path.parts:
        raise ValueError("artifact_path_traversal")
    local = PROJECT_ROOT / path
    if local.exists():
        return local
    for old, new in RELOCATIONS.items():
        prefix = Path(old)
        try:
            suffix = path.relative_to(prefix)
        except ValueError:
            continue
        relocated = PROJECT_ROOT / new / suffix
        if relocated.exists():
            return relocated
    # External archives keep the original layout; absence is not fabricated.
    return artifact_root() / path


def artifact_run(topic: str, run_id: str | None = None) -> Path:
    """Allocate an output identity without writing anything during imports.

    A caller resuming/finalizing a run supplies its identity explicitly. New
    runs get an independent directory, never an immutable input location.
    """
    label = uuid4().hex if run_id is None else run_id
    for part in (topic, label):
        path = Path(part)
        if (
            path.is_absolute()
            or len(path.parts) != 1
            or part in {"", ".", ".."}
            or ":" in part
            or "\\" in part
            or "/" in part
        ):
            raise ValueError("invalid_artifact_run_identity")
    return PROJECT_ROOT / "artifacts" / topic / label
