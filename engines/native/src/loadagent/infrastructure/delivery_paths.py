"""Resolve customer delivery paths relative to the delivered project."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping


DEFAULT_DELIVERY_DIR = "配载方案"


def resolve_delivery_output_root(
    config: Mapping[str, Any] | None,
    *,
    project_root: Path,
) -> Path:
    """Return the configured delivery root without depending on the process CWD."""
    environment_output = str(os.environ.get("LOADAGENT_OUTPUT_ROOT") or "").strip()
    if environment_output:
        configured = Path(environment_output).expanduser()
    else:
        output = (config or {}).get("output") if isinstance(config, Mapping) else {}
        output = output if isinstance(output, Mapping) else {}
        configured = Path(str(output.get("dir") or DEFAULT_DELIVERY_DIR)).expanduser()

    if configured.is_absolute():
        return configured.resolve()
    return (project_root / configured).resolve()
