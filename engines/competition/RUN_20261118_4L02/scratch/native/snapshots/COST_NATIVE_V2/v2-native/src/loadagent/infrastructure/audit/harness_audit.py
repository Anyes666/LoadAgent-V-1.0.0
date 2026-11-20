"""受控现场试用的脱敏审计与放行门禁。

该模块是显式副作用适配层；Planner、规则和问答核心不依赖本模块。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping

from src.loadagent.infrastructure.delivery_paths import resolve_delivery_output_root


AUDIT_CONTRACT_VERSION = "loadagent-harness-audit-v1"
SENSITIVE_KEYS = {
    "answer",
    "raw_question",
    "question",
    "cargo",
    "cargo_df",
    "vehicle_df",
    "result_df",
    "unplaced_df",
    "api_key",
    "access_token",
    "password",
    "secret",
    "absolute_path",
    "provider_response",
}


@dataclass(frozen=True)
class AuditPolicy:
    enabled: bool
    root: Path
    online_retention_days: int


@dataclass(frozen=True)
class AuditWriteResult:
    ok: bool
    event_path: str | None
    error_code: str | None = None
    archived_count: int = 0

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def audit_policy(config: Mapping[str, Any] | None, workspace_root: Path) -> AuditPolicy:
    settings = (config or {}).get("audit") if isinstance(config, Mapping) else {}
    settings = settings if isinstance(settings, Mapping) else {}
    output_root = resolve_delivery_output_root(config, project_root=workspace_root)
    relative_dir = str(settings.get("dir") or "运行审计")
    retention = settings.get("online_retention_days", 30)
    try:
        retention = int(retention)
    except (TypeError, ValueError):
        retention = 30
    return AuditPolicy(
        enabled=bool(settings.get("enabled", True)),
        root=(output_root / relative_dir).resolve(),
        online_retention_days=max(retention, 1),
    )


def _utc_now(now: datetime | None = None) -> datetime:
    value = now or datetime.now(timezone.utc)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _safe_int(value: object) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _rule_summary(decision: Mapping[str, Any]) -> dict[str, int]:
    summary = decision.get("risk_summary")
    summary = summary if isinstance(summary, Mapping) else {}
    return {
        "hard_fail_count": _safe_int(summary.get("hard_fail_count")),
        "warning_count": _safe_int(summary.get("warning_count")),
        "manual_review_count": _safe_int(summary.get("manual_review_count")),
        "not_evaluated_count": _safe_int(summary.get("not_evaluated_count")),
    }


def decision_event(
    decision: Mapping[str, Any], decision_fingerprint: str, *, elapsed_seconds: object = None
) -> dict[str, object]:
    """只从已展示的决策包提取计数、状态和哈希，不写入货物或车辆明细。"""
    audit = decision.get("audit") if isinstance(decision.get("audit"), Mapping) else {}
    conservation = (
        audit.get("cargo_conservation")
        if isinstance(audit.get("cargo_conservation"), Mapping)
        else {}
    )
    visualization = (
        decision.get("visualization") if isinstance(decision.get("visualization"), Mapping) else {}
    )
    return {
        "contract_version": AUDIT_CONTRACT_VERSION,
        "event_type": "decision_generated",
        "recorded_at": _utc_now().isoformat(),
        "trace_id": str(decision.get("trace_id") or ""),
        "decision_fingerprint": str(decision_fingerprint),
        "decision_status": str(decision.get("status") or "unknown"),
        "plan_type": str(decision.get("plan_type") or "none"),
        "executable": bool(decision.get("executable")),
        "input_hash": str(decision.get("input_hash") or ""),
        "config_hash": str(decision.get("config_hash") or ""),
        "rule_summary": _rule_summary(decision),
        "cargo_conservation_valid": bool(conservation.get("valid")),
        "visualization_valid": bool(visualization.get("valid")),
        "placed_count": len(decision.get("result_df") or []),
        "unplaced_count": len(decision.get("unplaced_df") or []),
        "elapsed_seconds": elapsed_seconds
        if elapsed_seconds is not None
        else decision.get("elapsed"),
        "error_codes": [
            str(item.get("code"))
            for item in (decision.get("errors") or [])
            if isinstance(item, Mapping)
        ],
    }


def chat_event(chat_entry: Mapping[str, Any]) -> dict[str, object]:
    """把已有问答审计压缩为不可逆的路由与状态事件。"""
    route = chat_entry.get("route") if isinstance(chat_entry.get("route"), Mapping) else {}
    return {
        "contract_version": AUDIT_CONTRACT_VERSION,
        "event_type": "chat_explained",
        "recorded_at": _utc_now().isoformat(),
        "trace_id": str(chat_entry.get("submitted_trace_id") or ""),
        "decision_fingerprint": str(chat_entry.get("displayed_fingerprint") or ""),
        "question_sha256": str(chat_entry.get("question_sha256") or ""),
        "audience": str(chat_entry.get("audience") or ""),
        "status": str(chat_entry.get("status") or "unknown"),
        "grounding_status": str(chat_entry.get("grounding_status") or ""),
        "provider_attempt_count": _safe_int(chat_entry.get("provider_attempt_count")),
        "boundary_code": route.get("boundary_code"),
        "tool_name": route.get("tool_name"),
        "verdict_code": chat_entry.get("verdict_code"),
        "manual_review_required": bool(chat_entry.get("manual_review_required", True)),
        "validation_error_codes": list(chat_entry.get("validation_error_codes") or []),
        "fallback_reason": chat_entry.get("fallback_reason"),
    }


def review_event(review: Mapping[str, Any], trace_id: object) -> dict[str, object]:
    note = str(review.get("reviewer_note") or "")
    return {
        "contract_version": AUDIT_CONTRACT_VERSION,
        "event_type": "manual_review_recorded",
        "recorded_at": _utc_now().isoformat(),
        "trace_id": str(trace_id or ""),
        "decision_fingerprint": str(review.get("decision_fingerprint") or ""),
        "review_status": str(review.get("review_status") or "unreviewed"),
        "review_note_sha256": hashlib.sha256(note.encode("utf-8")).hexdigest(),
    }


def _event_is_safe(event: Mapping[str, Any]) -> bool:
    for key, value in event.items():
        if str(key).lower() in SENSITIVE_KEYS:
            return False
        if isinstance(value, Mapping) and not _event_is_safe(value):
            return False
    return True


def _locked_append(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8", newline="") as handle:
        locked = False
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            locked = True
        try:
            handle.seek(0, os.SEEK_END)
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            if locked:
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def archive_expired(policy: AuditPolicy, *, now: datetime | None = None) -> list[Path]:
    """压缩已超过在线保留期的日审计文件；校验成功后才移除在线副本。"""
    if not policy.enabled:
        return []
    cutoff = _utc_now(now).date() - timedelta(days=policy.online_retention_days)
    events_dir = policy.root / "events"
    archived: list[Path] = []
    if not events_dir.exists():
        return archived
    for source in sorted(events_dir.glob("*.jsonl")):
        try:
            event_date = datetime.strptime(source.stem, "%Y-%m-%d").date()
        except ValueError:
            continue
        if event_date >= cutoff:
            continue
        target = policy.root / "archive" / f"{event_date:%Y-%m}" / f"{source.name}.gz"
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = source.read_bytes()
        with gzip.open(target, "wb") as compressed:
            compressed.write(payload)
        with gzip.open(target, "rb") as compressed:
            if compressed.read() != payload:
                raise OSError("audit_archive_verification_failed")
        source.unlink()
        archived.append(target)
    return archived


def append_event(
    policy: AuditPolicy, event: Mapping[str, Any], *, now: datetime | None = None
) -> AuditWriteResult:
    if not policy.enabled:
        return AuditWriteResult(ok=True, event_path=None)
    if not _event_is_safe(event):
        return AuditWriteResult(
            ok=False, event_path=None, error_code="audit_event_contains_sensitive_field"
        )
    try:
        archived = archive_expired(policy, now=now)
        timestamp = _utc_now(now)
        target = policy.root / "events" / f"{timestamp:%Y-%m-%d}.jsonl"
        payload = json.dumps(dict(event), ensure_ascii=False, sort_keys=True, allow_nan=False)
        _locked_append(target, payload)
        return AuditWriteResult(ok=True, event_path=str(target), archived_count=len(archived))
    except (OSError, TypeError, ValueError) as exc:
        return AuditWriteResult(
            ok=False, event_path=None, error_code=f"audit_write_failed:{type(exc).__name__}"
        )


def field_trial_gate(
    decision: Mapping[str, Any], audit_result: Mapping[str, Any] | AuditWriteResult | None
) -> dict[str, object]:
    """返回展示用门禁结论，不修改 Decision Package 或既有审核状态。"""
    if isinstance(audit_result, AuditWriteResult):
        audit_ok = audit_result.ok
    else:
        audit_ok = bool((audit_result or {}).get("ok"))
    audit = decision.get("audit") if isinstance(decision.get("audit"), Mapping) else {}
    conservation = (
        audit.get("cargo_conservation")
        if isinstance(audit.get("cargo_conservation"), Mapping)
        else {}
    )
    visualization = (
        decision.get("visualization") if isinstance(decision.get("visualization"), Mapping) else {}
    )
    risk = _rule_summary(decision)
    reasons: list[str] = []
    if not audit_ok:
        reasons.append("audit_write_failed")
    if str(decision.get("status")) != "complete_safe_plan" or not bool(decision.get("executable")):
        reasons.append("decision_not_complete_safe")
    if decision.get("unplaced_df"):
        reasons.append("cargo_unplaced")
    if (
        not str(decision.get("trace_id") or "")
        or not str(decision.get("input_hash") or "")
        or not str(decision.get("config_hash") or "")
    ):
        reasons.append("trace_or_hash_missing")
    if not bool(conservation.get("valid")):
        reasons.append("cargo_conservation_failed")
    if not bool(visualization.get("valid")):
        reasons.append("geometry_validation_failed")
    if risk["hard_fail_count"] or risk["manual_review_count"] or risk["not_evaluated_count"]:
        reasons.append("rule_or_manual_review_pending")
    return {
        "field_trial_ready": not reasons,
        "reasons": reasons,
        "audit_ok": audit_ok,
        "rule_summary": risk,
    }
