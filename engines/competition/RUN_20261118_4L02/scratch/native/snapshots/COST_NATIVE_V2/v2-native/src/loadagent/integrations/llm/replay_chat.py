"""Read-only replay explanations: model selects intent/templates, local code renders facts.

No browser cursor is implied. DAY refers to the archived terminal snapshot;
a vehicle refers to its original dispatch decision package.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import json
import math


class ReplayChatEvidenceError(ValueError):
    pass


class ConstrainedReplayProvider:
    """Expose only the existing intent/expression API, never the free-answer API."""

    def __init__(self, provider):
        self.provider = provider
        self.model = provider.model
        self.attempts = 0

    def classify_question(self, payload):
        self.attempts += 1
        return self.provider.classify_question(payload)

    def propose_expression_plan(self, payload, validation_error_codes=()):
        self.attempts += 1
        return self.provider.propose_expression_plan(payload, validation_error_codes)


def configured_replay_provider(root: Path, use_llm: bool):
    if not use_llm:
        return None, "offline"
    try:
        settings = json.loads((root / "config.json").read_text(encoding="utf-8")).get("llm", {})
    except (OSError, ValueError, AttributeError):
        return None, "configuration_unavailable"
    if not settings.get("enabled"):
        return None, "disabled"
    from .deepseek_answer_plan import DeepSeekExpressionPlanProvider, resolve_deepseek_api_key

    key = resolve_deepseek_api_key()
    if not key:
        return None, "not_configured"
    # One interactive request must not retry indefinitely. Preserve the installed
    # provider's model and endpoint; keep business records out of model prompts.
    provider = DeepSeekExpressionPlanProvider(
        api_key=key, timeout_seconds=12, max_retries=0, business_fact_access=False
    )
    return (
        (ConstrainedReplayProvider(provider), "configured")
        if provider.available
        else (None, "not_configured")
    )


def validate_replay_chat_evidence(artifact: dict, evidence: dict) -> dict:
    from src.loadagent.domain.operational_contracts import canonical_sha256

    run_id = artifact["simulation_run_id"]
    if (
        evidence["operation_replay"]["simulation_run_id"] != run_id
        or evidence["latest_fact_sha256"] != artifact["latest_fact_sha256"]
    ):
        raise ReplayChatEvidenceError("replay_chat_source_identity_mismatch")
    snapshot = evidence["snapshot"]
    if (
        snapshot.get("execution_scope") != "SIMULATION"
        or snapshot.get("external_writeback_count") != 0
        or snapshot.get("production_release_allowed")
    ):
        raise ReplayChatEvidenceError("replay_chat_simulation_scope_required")
    dispatches = {}
    blocked = {}
    for dispatch in snapshot["dispatches"]:
        vehicle = dispatch["vehicle_instance_id"]
        if vehicle in dispatches:
            raise ReplayChatEvidenceError("replay_chat_duplicate_vehicle")
        package = dispatch.get("decision_package")
        if (
            not isinstance(package, dict)
            or package.get("contract_version") != "commercial-prototype-v1"
        ):
            raise ReplayChatEvidenceError("replay_chat_package_missing")
        binding = dict(package.get("simulation_binding") or {})
        expected = binding.pop("decision_package_sha256", None)
        body = {**package, "simulation_binding": binding}
        if (
            not expected
            or canonical_sha256(body) != expected
            or dispatch.get("decision_package_sha256") != expected
        ):
            raise ReplayChatEvidenceError("replay_chat_package_hash_mismatch")
        if binding.get("task_id") != dispatch.get("task_id"):
            raise ReplayChatEvidenceError("replay_chat_task_mismatch")
        rows = package.get("result_df") or []
        ids = [row["cargo_id"] for row in rows]
        if (
            len(ids) != len(set(ids))
            or len(dispatch["loaded_cargo_ids"]) != len(set(dispatch["loaded_cargo_ids"]))
            or set(ids) != set(dispatch["loaded_cargo_ids"])
            or any(row.get("vehicle_id") != vehicle for row in rows)
        ):
            blocked[vehicle] = {
                "reason": "replay_chat_dispatch_cargo_mismatch",
                "package_count": len(ids),
                "dispatch_count": len(dispatch["loaded_cargo_ids"]),
            }
        assurance = package.get("simulation_assurance") or {}
        if (
            assurance.get("execution_scope") != "SIMULATION"
            or assurance.get("release_allowed") is not False
            or assurance.get("external_writeback_count") != 0
        ):
            raise ReplayChatEvidenceError("replay_chat_package_scope_required")
        dispatches[vehicle] = dispatch
    if len(dispatches) != artifact["summary"]["dispatch_count"]:
        raise ReplayChatEvidenceError("replay_chat_dispatch_count_mismatch")
    return {
        "artifact": artifact,
        "snapshot": snapshot,
        "dispatches": dispatches,
        "blocked_vehicles": blocked,
        "source": {
            "run_id": run_id,
            "source_file_sha256": artifact["source_file_sha256"],
            "latest_fact_sha256": evidence["latest_fact_sha256"],
            "state_sha256": snapshot["state_sha256"],
        },
    }


def load_replay_chat_context(
    database: Path, run_id: str, expected_source: str, expected_tail: str
) -> dict:
    from src.loadagent.exports.completed_replay_artifact import (
        artifact_path,
        read_completed_artifact,
        file_sha256,
        has_wal_frames,
    )

    artifact = read_completed_artifact(artifact_path(database, run_id), database, run_id)
    if (
        artifact["source_file_sha256"] != expected_source
        or artifact["latest_fact_sha256"] != expected_tail
    ):
        raise ReplayChatEvidenceError("replay_chat_display_source_changed")
    from src.loadagent.application.simulation.completed_replay import load_completed_replay

    evidence = load_completed_replay(database, run_id)
    if has_wal_frames(database) or file_sha256(database) != expected_source:
        raise ReplayChatEvidenceError("replay_chat_source_changed_during_read")
    return validate_replay_chat_evidence(artifact, evidence)


_DAY_TOPICS = ("summary", "inventory", "scope", "unsupported")


def _day_topic(question: str) -> str:
    if any(word in question for word in ("为什么", "原因", "预测", "明天", "最优", "利润", "成本")):
        return "unsupported"
    if any(word in question for word in ("积压", "待运", "库存", "剩余", "没发")):
        return "inventory"
    if any(word in question for word in ("真实", "模拟", "边界", "能力", "上线", "企业")):
        return "scope"
    if any(
        word in question
        for word in ("概况", "概述", "总结", "完成", "发了", "多少", "一天", "这天")
    ):
        return "summary"
    return "unsupported"


def _day_answer(context, question, provider):
    topic = _day_topic(question)
    status = "local_only"
    if provider is not None:
        try:
            raw = provider.classify_question(
                {
                    "question": question,
                    "allowed_intents": list(_DAY_TOPICS),
                    "allowed_entity_refs": ["NONE"],
                }
            )
            if (
                set(raw) != {"version", "intent", "entity_ref", "step_no"}
                or raw["version"] != "query-intent-v1"
                or raw["intent"] not in _DAY_TOPICS
                or raw["entity_ref"] != "NONE"
                or raw["step_no"] is not None
            ):
                raise ValueError("invalid_replay_intent")
            # Causes/predictions cannot be established from daily totals, even if
            # the model incorrectly classifies the question as a summary.
            if not any(
                word in question
                for word in ("为什么", "原因", "预测", "明天", "最优", "利润", "成本")
            ):
                topic = raw["intent"]
            status = "validated"
        except (RuntimeError, ValueError, TypeError, KeyError):
            status = "provider_validation_failed"
        except Exception:
            status = "provider_transport_failed"
    summary = context["artifact"]["summary"]
    refs = []
    if topic in {"summary", "inventory"}:
        keys = ["dispatch_count", "dispatched_count", "ready_count", "external_events", "actions"]
        refs = [{"source_path": "artifact.summary." + key, "value": summary[key]} for key in keys]
        answer = (
            f"这份一日归档记录了 {summary['dispatch_count']:,} 次模拟发运、{summary['dispatched_count']:,} 件已发货物，"
            f"终点仍有 {summary['ready_count']:,} 件 READY 待运货物。共处理 {summary['external_events']:,} 个外部事件，形成 {summary['actions']:,} 条作业动作。"
            "运行结束不等于所有货物都已发完。这里只说明已记录的结果，不能从这些汇总数字推断积压原因。"
        )
    elif topic == "scope":
        answer = "这是企业单日派生的模拟运行归档。解释只读取已经保存的事实，不能修改装载坐标、规则或批准发车。货物尺寸及部分运营参数含模拟假设；场地与行驶动画为展示示意，不代表企业实测作业耗时。"
        refs = [
            {
                "source_path": "snapshot.execution_scope",
                "value": context["snapshot"]["execution_scope"],
            },
            {"source_path": "snapshot.external_writeback_count", "value": 0},
        ]
    else:
        answer = "当前一日汇总证据不足以回答这个问题。可以询问一日概况、待运数量或模拟边界；车次的装载、规则和候选依据，请切换到相应车辆的归档决策。因果推断、未来预测和全局最优不能仅凭结果汇总确认。"
    return {
        "answer": answer,
        "grounding_status": status,
        "evidence_items": refs,
        "status": "answered" if refs else "insufficient_evidence",
    }


def capacity_basis(dispatch: dict) -> list[dict]:
    package = dispatch["decision_package"]
    vehicle = next(
        (
            v
            for v in package.get("vehicle_plan", [])
            if v.get("vehicle_id") == dispatch["vehicle_instance_id"]
        ),
        None,
    )
    if vehicle is None:
        return []
    declared = vehicle.get("volume_m3")
    dimensions = [
        vehicle.get(key) for key in ("inner_length_cm", "inner_width_cm", "inner_height_cm")
    ]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in dimensions):
        return []
    geometry = math.prod(dimensions) / 1_000_000
    return [
        {"source_path": "decision_package.vehicle_plan.volume_m3", "value": declared, "unit": "m³"},
        {
            "source_path": "derived: inner_length_cm * inner_width_cm * inner_height_cm / 1000000",
            "value": geometry,
            "unit": "m³",
        },
        {
            "source_path": "decision_package.metrics.volume_utilization",
            "value": package.get("metrics", {}).get("volume_utilization"),
        },
    ]


def _capacity_answer(dispatch: dict) -> dict:
    package = dispatch["decision_package"]
    metrics = package.get("metrics", {})
    refs = capacity_basis(dispatch)
    statements = ["以下是该车发运决策的装载指标，不能据此推断选车原因或批准发车。"]
    for key, label in (
        ("volume_utilization", "原决策空间装载率"),
        ("weight_utilization", "原决策重量装载率"),
    ):
        value = metrics.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            statements.append(f"{label} {value:.1%}。")
            refs.append({"source_path": "decision_package.metrics." + key, "value": value})
        else:
            statements.append(f"{label}未记录。")
    if len(refs) >= 3 and refs[0]["source_path"] == "decision_package.vehicle_plan.volume_m3":
        declared, geometry = refs[0]["value"], refs[1]["value"]
        declared_text = (
            f"{declared:g}"
            if isinstance(declared, (int, float)) and math.isfinite(declared)
            else "未记录"
        )
        statements.append(
            f"原决策容积配置 {declared_text} m³，3D车厢内尺寸换算 {geometry:g} m³。两种分母可能不同，界面空间装载率不能直接与原决策混用。"
        )
    statements.append("这些指标属于这份单车决策；单车未装数不等于日终待运数。")
    return {
        "answer": "".join(statements),
        "status": "answered",
        "grounding_status": "local_only",
        "grounding_passed": True,
        "evidence_items": refs,
        "capacity_basis": capacity_basis(dispatch),
        "package_sha256": dispatch["decision_package_sha256"],
    }


def answer_replay_question(
    context: dict,
    scope: str,
    question: str,
    *,
    provider=None,
    provider_status="offline",
    recent_entity=None,
) -> dict:
    question = str(question).strip()
    if not question or len(question) > 1500:
        raise ValueError("replay_chat_question_length")
    if provider is not None and not isinstance(provider, ConstrainedReplayProvider):
        raise TypeError("replay_chat_constrained_provider_required")
    previous_attempts = provider.attempts if provider else 0
    if scope == "DAY":
        result = _day_answer(context, question, provider)
    elif scope in context.get("blocked_vehicles", {}):
        mismatch = context["blocked_vehicles"][scope]
        result = {
            "answer": f"该车证据不一致，已暂停解释：原决策包记录 {mismatch['package_count']} 件，最终发运记录 {mismatch['dispatch_count']} 件。不能把这份决策包当作最终完整装载依据。请核对补装/调整记录及绑定版本。",
            "grounding_status": "evidence_blocked",
            "status": "blocked",
            "evidence_items": [
                {
                    "source_path": "decision_package.result_df.count",
                    "value": mismatch["package_count"],
                },
                {
                    "source_path": "dispatch.loaded_cargo_ids.count",
                    "value": mismatch["dispatch_count"],
                },
            ],
        }
    else:
        dispatch = context["dispatches"].get(scope)
        if dispatch is None:
            raise ReplayChatEvidenceError("replay_chat_vehicle_not_in_run")
        if any(word in question for word in ("装载率", "利用率", "容积口径")):
            result = _capacity_answer(dispatch)
        else:
            from src.loadagent.application.operator_application import decision_fingerprint
            from .decision_chat import ask_decision_question, next_recent_entity

            package = dispatch["decision_package"]
            before = decision_fingerprint(package)
            response = ask_decision_question(
                package,
                question,
                "dispatcher",
                before,
                provider=provider,
                recent_entity=recent_entity,
                active_context={
                    "active_plan_id": package["trace_id"],
                    "decision_fingerprint": before,
                    "active_vehicle_id": scope,
                    "enterprise_release_allowed": False,
                    "enterprise_safety_status": "SIMULATION_ONLY",
                },
            )
            if decision_fingerprint(package) != before:
                raise ReplayChatEvidenceError("replay_chat_package_mutated")
            result = response.to_dict()
            # Do not display a rejected model answer. The existing chat service
            # normally returns a local fallback; this also guards future changes.
            if not result.get("grounding_passed", False):
                result["answer"] = (
                    "该回答未通过证据校验，已停止展示。请查看原始决策证据，或换一个明确的问题。"
                )
            result["recent_entity"] = next_recent_entity(response)
            result["capacity_basis"] = capacity_basis(dispatch)
            result["package_sha256"] = dispatch["decision_package_sha256"]
    attempts = (provider.attempts - previous_attempts) if provider else 0
    result.update(
        {
            "question": question,
            "scope": scope,
            "source_identity": deepcopy(context["source"]),
            "provider_attempt_count": attempts,
            "provider_configuration": provider_status,
            "model": provider.model if provider else None,
            "expression_mode": "LLM选择意图/模板，本地证据生成回答"
            if attempts and result["grounding_status"] == "validated"
            else "本地事实回答",
            "context_label": "归档日终概况（非当前回放游标）"
            if scope == "DAY"
            else "该车发运时的原始决策包（非当前回放游标）",
        }
    )
    return result
