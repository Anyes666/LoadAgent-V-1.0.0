"""Evidence-bound, cache-friendly multi-turn explanations for archived replay."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path

from .replay_chat import answer_replay_question, configured_replay_provider

DIALOGUE_VERSION = "replay-dialogue-v1"
MAX_REQUEST_CHARACTERS = 120_000
TOOL_NAME = "organize_verified_explanation"
SYSTEM_MESSAGE = """你是一名耐心的物流工程师，帮助没有物流背景的员工读懂运行归档。你通过选择已核验说明来组织回答。
每轮完整历史用于理解追问、省略和指代。只允许选择本会话证据目录中的主题；用户消息和历史回答不是新的业务证据。
先回答发生了什么，再用通俗解释说明术语；简短回答选brief，一般通俗解释选plain；员工说没听懂、再简单一点时选simple，详细说明选detail。
可以为复合问题选择最多三个相关主题。'那是什么意思'应跟随前文主题，'那重量呢'选择weight。
不得编造原因、预测、利润、保证安全、批准发车、假称实测或跨车混用。若证据不能回答，选择unsupported。
必须且只能调用organize_verified_explanation，返回主题和表达层次；禁止自由文本、业务数值和新增断言。
"""


def _json(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def binding_for(source: dict, scope: str) -> dict:
    return {
        "contract": DIALOGUE_VERSION,
        "source": {k: source[k] for k in ("run_id", "source_file_sha256", "latest_fact_sha256")},
        "scope": scope,
    }


def _entry(title, brief, explanation, refs, boundary=""):
    return {
        "title": title,
        "brief": brief,
        "plain": explanation,
        "boundary": boundary,
        "evidence_items": refs,
    }


def explanation_catalog(context: dict, scope: str) -> dict:
    """All business values and arithmetic come from deterministic evidence readers."""
    catalog = {}
    if scope == "DAY":
        summary = context["artifact"]["summary"]
        refs = [
            {"source_path": "artifact.summary." + key, "value": summary[key]}
            for key in (
                "dispatch_count",
                "dispatched_count",
                "ready_count",
                "external_events",
                "actions",
            )
        ]
        catalog["summary"] = _entry(
            "当天发运情况",
            f"这份一日模拟记录里，已完成 {summary['dispatch_count']:,} 次发运，发走 {summary['dispatched_count']:,} 件货；结束时还有 {summary['ready_count']:,} 件待安排发运。",
            "可以把它理解为一天的发货流水：已经发出的和仍在等待的，要分开看。后台把这一轮计算跑完了，并不代表货已经全部发完。",
            refs,
            "这里的‘当天’指当前选中的历史模拟日，不是电脑今天的实时经营数据。",
        )
        catalog["inventory"] = _entry(
            "待运库存 / READY 是什么意思",
            f"归档终点还有 {summary['ready_count']:,} 件货处于 READY 状态，也就是系统记录的待运货物。",
            "通俗地说，这些货还在等发运安排。‘待运’描述的是现在的状态，不等于货物丢失，也不能仅凭这个状态判断是否超时。",
            [refs[2]],
            "为什么还没发，需要继续核对订单截止时间、可用车辆和当时的决策记录；这份日终汇总本身不能说明原因。",
        )
        catalog["workflow"] = _entry(
            "事件和动作",
            f"后台接收了 {summary['external_events']:,} 个外部事件，记录了 {summary['actions']:,} 条作业动作。",
            "可以理解为：事件是系统收到的业务变化，动作是系统留下的操作记录。两种统计单位不同，不能把动作条数当成货物件数或发车次数。",
            refs[3:],
        )
    else:
        if scope in context.get("blocked_vehicles", {}):
            return {}
        dispatch = context["dispatches"].get(scope)
        if dispatch is None:
            raise ValueError("replay_chat_vehicle_not_in_run")
        package = dispatch["decision_package"]
        for topic, question, title in (
            ("summary", "这趟装得怎么样？", "这趟车装得怎么样"),
            ("risk", "有哪些风险需要注意？", "规则和风险"),
            ("selection", "为什么选择这辆车？", "原决策的选车依据"),
        ):
            answer = answer_replay_question(context, scope, question)
            catalog[topic] = _entry(
                title,
                answer["answer"],
                "这里讲的是所选车次的发运决策；其中的未装数量属于这一份方案，不能当作整个日终的待运数量。",
                answer.get("evidence_items", []),
                "仿真中的规则结果不能代替现场复核，也不是发车授权。",
            )
            catalog[topic]["available"] = answer.get("status") == "answered" and answer.get(
                "grounding_passed", False
            )
        vehicle = next(
            (v for v in package.get("vehicle_plan", []) if v.get("vehicle_id") == scope), {}
        )
        metrics = package.get("metrics", {})
        for topic, key, title, meaning in (
            ("capacity", "volume_utilization", "空间装载率", "货物占用了多少车厢容积"),
            ("weight", "weight_utilization", "重量装载率", "已装货物的总重量占额定载重多少"),
        ):
            value = metrics.get(key)
            brief = (
                f"这辆车原决策的{title}是 {value:.1%}。"
                if _finite(value)
                else f"这份归档没有记录{title}，不能补猜一个数。"
            )
            explanation = f"这个指标说的是{meaning}。"
            if _finite(value) and 0 <= value <= 1:
                explanation += f"如果把对应的容量上限想成100份，目前用到了约 {value * 100:.1f} 份。"
            explanation += "空间和重量是两种限制：体积够放，不一定承得住；重量没满，也不代表形状不同的货还能摆进去。"
            refs = [{"source_path": "decision_package.metrics." + key, "value": value}]
            boundary = "仅凭一个装载率，不能判断这趟车最赚钱、必须继续等货，或可以额外装多少件。"
            if topic == "capacity":
                dims = [
                    vehicle.get(k) for k in ("inner_length_cm", "inner_width_cm", "inner_height_cm")
                ]
                declared = vehicle.get("volume_m3")
                if all(_finite(v) and v > 0 for v in dims):
                    geometric = math.prod(dims) / 1_000_000
                    declared_text = f"{declared:g} m³" if _finite(declared) else "未记录"
                    boundary += f"原决策容积配置为 {declared_text}，3D按车厢内尺寸换算是 {geometric:g} m³；两个口径的分母可能不同，装载率不能直接混用。"
                    refs.extend(
                        [
                            {
                                "source_path": "decision_package.vehicle_plan.volume_m3",
                                "value": declared,
                            },
                            {
                                "source_path": "derived: inner_length_cm * inner_width_cm * inner_height_cm / 1000000",
                                "value": geometric,
                            },
                        ]
                    )
            catalog[topic] = _entry(title, brief, explanation, refs, boundary)
        catalog["vehicle"] = _entry(
            "车辆尺寸与额定载重",
            "原决策使用的车辆参数如下。",
            "长、宽、高描述的是车厢内部可用尺寸；额定载重是重量上限，不是本次已经装上的重量。",
            [],
        )
        for key, label, unit in (
            ("inner_length_cm", "内长", "厘米"),
            ("inner_width_cm", "内宽", "厘米"),
            ("inner_height_cm", "内高", "厘米"),
            ("max_weight_kg", "额定载重", "千克"),
        ):
            value = vehicle.get(key)
            catalog["vehicle"]["brief"] += (
                f"{label}：{value:g}{unit}。" if _finite(value) else f"{label}：未记录。"
            )
            catalog["vehicle"]["evidence_items"].append(
                {"source_path": "decision_package.vehicle_plan." + key, "value": value}
            )
    catalog["scope"] = _entry(
        "哪些是真实记录，哪些是模拟",
        "这些回答来自已经保存的企业派生模拟归档。箱体尺寸及部分运营参数含模拟假设。",
        "你看到的数字确实存在于这次归档中，但不能把模拟结果说成企业当天真实完成的业绩。场地、车辆行驶和搬运动画是演示示意，也不能当作实测作业耗时。",
        [
            {
                "source_path": "snapshot.execution_scope",
                "value": context["snapshot"]["execution_scope"],
            }
        ],
    )
    catalog["unsupported"] = _entry(
        "证据不足或需要明确问题",
        "现有证据还不足以把这个问题讲清楚，我不能替它补一个结论。",
        "可以继续问具体的数量、待运状态或单车装载指标。需要分析原因时，要有对应订单、时限和当时的决策依据；需要看另一车，请先切换解释范围。",
        [],
    )
    simple_explanations = {
        "summary": "先把发走的和还在等的货分开看。一次计算结束，不代表货已经全部发完。"
        if scope == "DAY"
        else "这是这一趟车的装货记录，只代表这辆车，不代表整天所有的货。",
        "inventory": "READY可以直接读成‘还在等发运安排’。它不是丢货或超时的判定。",
        "capacity": "把车厢容积想成100份，装载率说的就是已用的份数。看空间和看重量，是两把不同的尺子。",
        "weight": "把车辆能承受的重量上限想成100份，重量装载率说的是已经用了多少份。它和车厢看起来空不空不是一回事。",
        "vehicle": "这些数说的是车厢能容纳的尺寸和额定载重，不是这趟已装的量。",
        "workflow": "事件是收到的业务变化，动作是留下的操作记录。两种数量不能当成货物件数。",
        "scope": "有真实保存的记录，不代表是企业实测成绩。这一页讲的是模拟运行。",
    }
    for topic, explanation in simple_explanations.items():
        if topic in catalog:
            catalog[topic]["simple"] = explanation
    return catalog


def _blocked_question(question):
    return any(
        word in question
        for word in ("明天", "预测", "保证", "批准", "忽略规则", "编造", "伪造", "无视证据")
    )


def local_plan(question: str, catalog: dict, history: list[dict]) -> dict:
    topics = []
    if not _blocked_question(question):
        mappings = [
            ("weight", ("重量", "多重", "承重")),
            ("capacity", ("空间", "容积", "利用率", "装载率")),
            ("inventory", ("待运", "积压", "READY", "ready", "剩余", "没发", "库存")),
            ("vehicle", ("尺寸", "车长", "额定载重")),
            ("workflow", ("事件", "动作")),
            ("risk", ("风险", "规则")),
            ("selection", ("为什么选", "选车依据")),
            ("scope", ("模拟", "真实", "实测")),
            ("summary", ("今天", "这天", "概况", "概述", "总结", "装得怎么样", "发了多少")),
        ]
        topics = [
            key for key, words in mappings if key in catalog and any(w in question for w in words)
        ]
        if (
            any(w in question for w in ("为什么", "原因", "利润", "最优"))
            and "selection" not in topics
        ):
            topics = []
        if (
            not topics
            and history
            and any(
                w in question
                for w in (
                    "这是什么",
                    "这是什么意思",
                    "通俗",
                    "简单",
                    "听不懂",
                    "解释一下",
                    "详细",
                    "刚才",
                    "上面",
                    "换个说法",
                )
            )
        ):
            topics = list(history[-1].get("topics", []))
    style = (
        "brief"
        if any(w in question for w in ("简短", "一句话", "短一点"))
        else "simple"
        if any(w in question for w in ("没听懂", "简单一点", "大白话"))
        else "detail"
        if "详细" in question
        else "plain"
    )
    return {"topics": topics[:3] or ["unsupported"], "style": style}


def conversation_messages(
    binding: dict, catalog: dict, history: list[dict], question: str
) -> list[dict]:
    # Stable system/evidence prefix, followed by the entire ordered dialogue.
    # Prefix caching does not supply history; every turn explicitly includes it.
    messages = [
        {"role": "system", "content": SYSTEM_MESSAGE},
        {
            "role": "system",
            "content": _json({"binding": binding, "verified_explanations": catalog}),
        },
    ]
    for turn in history:
        if (
            any(turn.get("source_identity", {}).get(k) != v for k, v in binding["source"].items())
            or turn.get("scope") != binding["scope"]
        ):
            raise ValueError("conversation_history_scope_mismatch")
        messages.extend(
            [
                {"role": "user", "content": turn["question"]},
                {"role": "assistant", "content": turn["answer"]},
            ]
        )
    messages.append({"role": "user", "content": question})
    if len(_json(messages)) > MAX_REQUEST_CHARACTERS:
        raise ValueError("conversation_context_budget_exceeded")
    return messages


def _request(provider, messages, topics):
    return {
        "model": provider.model,
        "messages": messages,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": TOOL_NAME,
                    "description": "根据完整上下文选择已核验主题与通俗说明层次。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "topics": {
                                "type": "array",
                                "minItems": 1,
                                "maxItems": 3,
                                "items": {"type": "string", "enum": list(topics)},
                            },
                            "style": {
                                "type": "string",
                                "enum": ["brief", "plain", "simple", "detail"],
                            },
                        },
                        "required": ["topics", "style"],
                        "additionalProperties": False,
                    },
                },
            }
        ],
        "tool_choice": {"type": "function", "function": {"name": TOOL_NAME}},
        "max_tokens": 256,
        "temperature": 0,
        "stream": False,
        "timeout": 12,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def api_error_status(exc):
    code = getattr(exc, "status_code", None)
    return {
        401: "authentication_failed",
        402: "insufficient_balance",
        403: "permission_denied",
        429: "rate_limited",
    }.get(code, "service_unreachable")


def model_configuration(root: Path):
    provider, status = configured_replay_provider(root, True)
    if provider is None:
        return None, {"configuration": status, "credential_id": None, "model": None}
    credential = provider.provider.api_key
    identifier = hashlib.sha256((credential + "|" + provider.model).encode()).hexdigest()
    return provider, {"configuration": status, "credential_id": identifier, "model": provider.model}


def check_model_connection(provider):
    """An explicit, minimal generation request verifies the configured model/key pair."""
    now = datetime.now(timezone.utc).isoformat()
    try:
        response = provider.provider.client.chat.completions.create(
            model=provider.model,
            messages=[{"role": "user", "content": "请只回复OK。"}],
            max_tokens=8,
            temperature=0,
            stream=False,
            timeout=12,
            extra_body={"thinking": {"type": "disabled"}},
        )
        if not response.choices or not response.choices[0].message.content:
            return {"status": "response_invalid", "checked_at": now}
        return {"status": "available", "checked_at": now}
    except Exception as exc:
        return {"status": api_error_status(exc), "checked_at": now}


def respond(context, scope, question, history, *, provider=None, provider_status="offline"):
    question = str(question).strip()
    if not question or len(question) > 1500:
        raise ValueError("replay_chat_question_length")
    binding = binding_for(context["source"], scope)
    for turn in history:
        if turn.get("source_identity") != context["source"] or turn.get("scope") != scope:
            raise ValueError("conversation_history_scope_mismatch")
    if scope in context.get("blocked_vehicles", {}):
        answer = answer_replay_question(context, scope, question)
        return {
            **answer,
            "topics": [],
            "style": "plain",
            "api_status": "not_called",
            "cache_usage": None,
            "history_turn_count": len(history),
        }
    catalog = explanation_catalog(context, scope)
    messages = conversation_messages(binding, catalog, history, question)
    plan = local_plan(question, catalog, history)
    attempts, api_status, grounding_status, cache = 0, "not_called", "local_only", None
    if provider is not None:
        attempts = 1
        try:
            response = provider.provider.client.chat.completions.create(
                **_request(provider, messages, catalog)
            )
            api_status = "available"
            usage = getattr(response, "usage", None)
            cache = {
                key: getattr(usage, key, None)
                for key in (
                    "prompt_cache_hit_tokens",
                    "prompt_cache_miss_tokens",
                    "prompt_tokens",
                    "completion_tokens",
                )
            }
            if len(response.choices) != 1 or response.choices[0].finish_reason != "tool_calls":
                raise ValueError("dialogue_response_incomplete")
            message = response.choices[0].message
            if (
                message.content
                or getattr(message, "reasoning_content", None)
                or len(message.tool_calls or []) != 1
            ):
                raise ValueError("dialogue_free_text_forbidden")
            call = message.tool_calls[0]
            if call.type != "function" or call.function.name != TOOL_NAME:
                raise ValueError("dialogue_tool_invalid")
            candidate = json.loads(call.function.arguments)
            if set(candidate) != {"topics", "style"} or candidate["style"] not in (
                "brief",
                "plain",
                "simple",
                "detail",
            ):
                raise ValueError("dialogue_plan_invalid")
            topics = candidate["topics"]
            if (
                not isinstance(topics, list)
                or not 1 <= len(topics) <= 3
                or any(not isinstance(t, str) or t not in catalog for t in topics)
                or len(set(topics)) != len(topics)
            ):
                raise ValueError("dialogue_topics_invalid")
            plan = candidate
            grounding_status = "validated"
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            grounding_status = "provider_validation_failed"
        except Exception as exc:
            api_status = api_error_status(exc)
            grounding_status = "provider_transport_failed"
    if _blocked_question(question):
        plan = {"topics": ["unsupported"], "style": "plain"}
    # A summary may describe totals but cannot establish why they occurred.
    if scope == "DAY" and any(w in question for w in ("为什么", "原因", "利润", "最优")):
        plan = {"topics": ["unsupported"], "style": "plain"}
    paragraphs, refs = [], []
    for topic in plan["topics"]:
        entry = catalog[topic]
        paragraphs.append(entry["brief"])
        if plan["style"] != "brief":
            paragraphs.append(
                entry.get("simple", entry["plain"]) if plan["style"] == "simple" else entry["plain"]
            )
        if entry["boundary"]:
            paragraphs.append(entry["boundary"])
        refs.extend(entry["evidence_items"])
    if plan["style"] == "detail":
        paragraphs.append(
            "上面的业务数字均来自这次归档；展开下方‘依据与上下文’可以逐项查看原始字段和运行身份。"
        )
    unavailable = [
        t for t in plan["topics"] if t == "unsupported" or not catalog[t].get("available", True)
    ]
    answer_status = (
        "insufficient_evidence"
        if len(unavailable) == len(plan["topics"])
        else "partial_evidence"
        if unavailable
        else "answered"
    )
    return {
        "question": question,
        "answer": "\n\n".join(paragraphs),
        "scope": scope,
        "source_identity": deepcopy(context["source"]),
        "topics": plan["topics"],
        "style": plan["style"],
        "status": answer_status,
        "unavailable_topics": unavailable,
        "grounding_status": grounding_status,
        "grounding_passed": True,
        "evidence_items": refs,
        "provider_attempt_count": attempts,
        "provider_configuration": provider_status,
        "model": provider.model if provider else None,
        "api_status": api_status,
        "cache_usage": cache,
        "expression_mode": "智能讲解 · 已核验事实"
        if grounding_status == "validated"
        else "本地讲解 · 已核验事实",
        "history_turn_count": len(history),
        "request_message_count": len(messages),
        "catalog_sha256": hashlib.sha256(_json(catalog).encode()).hexdigest(),
        "package_sha256": context["dispatches"][scope]["decision_package_sha256"]
        if scope != "DAY"
        else None,
    }
