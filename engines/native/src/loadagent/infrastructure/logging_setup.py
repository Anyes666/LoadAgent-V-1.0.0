"""Unified logging bootstrap for LoadAgent.

The codebase previously had zero ``import logging`` — solver, export, LLM
degradation and persistence failures were all silent.  This module provides a
single idempotent :func:`setup_logging` that app writes to ``.loadagent/``
(next to the shadow database, already gitignored) and to stderr.

Entry points (``operator_console.py``, ``enterprise_app.py``) call
:func:`setup_logging` once at startup; callers just use
``logging.getLogger("loadagent.<layer>.<module>")`` afterwards.
"""

from __future__ import annotations

import logging
from pathlib import Path

_LOGGING_INITIALIZED = False

# src/loadagent/infrastructure/logging_setup.py -> parents[3] is the repo root.
_REPO_ROOT = Path(__file__).resolve().parents[3]

_DEFAULT_LOG_DIR = _REPO_ROOT / ".loadagent"
_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def setup_logging(
    *,
    level: int = logging.INFO,
    log_dir: str | Path | None = None,
) -> None:
    """Idempotently configure root logging with console + file handlers.

    Falls back to a warning on stderr if the log directory is not writable,
    instead of crashing the app (logging must never break the UI).
    """
    global _LOGGING_INITIALIZED
    if _LOGGING_INITIALIZED:
        return
    directory = Path(log_dir) if log_dir is not None else _DEFAULT_LOG_DIR
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(directory / "loadagent.log", encoding="utf-8"))
    except OSError:
        # Best effort: continue with console-only logging.
        logging.basicConfig(
            level=level,
            format=_LOG_FORMAT,
            handlers=[handlers[0]],
            force=True,
        )
        _LOGGING_INITIALIZED = True
        logging.getLogger("loadagent.infrastructure.logging_setup").warning(
            "log file unavailable under %s; falling back to console-only logging",
            directory,
        )
        return
    logging.basicConfig(level=level, format=_LOG_FORMAT, handlers=handlers, force=True)
    _LOGGING_INITIALIZED = True
    logging.getLogger("loadagent").info("logging initialized: %s", directory / "loadagent.log")


def get_logger(name: str) -> logging.Logger:
    """Convenience wrapper so callers never need to know the namespace rule."""
    return logging.getLogger(f"loadagent.{name}")
