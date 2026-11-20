"""DeepSeek provider that may emit only a governed risk explanation plan."""

from __future__ import annotations

import json
from typing import Any, Mapping

try:
    from openai import OpenAI
except Exception:  # pragma: no cover - optional runtime dependency
    OpenAI = None

from src.loadagent.integrations.llm.deepseek_answer_plan import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT_SECONDS,
    build_deepseek_client_options,
    resolve_deepseek_api_key,
)


RISK_PLAN_TOOL_NAME = "emit_risk_explanation_plan"
RISK_PLAN_SYSTEM_MESSAGE = (
    "你是 LoadAgent 的风险说明计划路由器。你看不到、也不能请求任何业务事实。"
    "你只能从给定枚举中选择受众、风险类别顺序、本地模板编号和详细程度。"
    "禁止输出最终文字、风险结论、数字、实体 ID、坐标、阈值、事实引用或处置建议。"
    "必须调用 emit_risk_explanation_plan；禁止输出普通文本或推理内容。"
)


def risk_plan_tool_schema() -> list[dict]:
    """Return the sole meta-tool schema; it accepts no business facts."""
    from src.loadagent.exports.rule_risk_presentation import AUDIENCES, GROUP_CODES

    section = {
        "type": "object",
        "properties": {
            "group_code": {"type": "string", "enum": list(GROUP_CODES)},
            "template_id": {
                "type": "string",
                "enum": [f"{audience}_risk_group_v1" for audience in AUDIENCES],
            },
            "detail_level": {
                "type": "string",
                "enum": ["brief", "standard", "detailed"],
            },
        },
        "required": ["group_code", "template_id", "detail_level"],
        "additionalProperties": False,
    }
    parameters = {
        "type": "object",
        "properties": {
            "version": {"type": "string", "enum": ["risk-explanation-plan-v1"]},
            "audience": {"type": "string", "enum": list(AUDIENCES)},
            "section_order": {
                "type": "array",
                "items": {"type": "string", "enum": list(GROUP_CODES)},
                "uniqueItems": True,
            },
            "sections": {"type": "array", "items": section},
            "include_status_boundaries": {"type": "boolean"},
            "include_recovery_actions": {"type": "boolean"},
            "needs_clarification": {"type": "boolean"},
            "clarification_code": {
                "anyOf": [
                    {"type": "null"},
                    {
                        "type": "string",
                        "enum": ["AUDIENCE_REQUIRED", "DETAIL_LEVEL_REQUIRED"],
                    },
                ]
            },
        },
        "required": [
            "version",
            "audience",
            "section_order",
            "sections",
            "include_status_boundaries",
            "include_recovery_actions",
            "needs_clarification",
            "clarification_code",
        ],
        "additionalProperties": False,
    }
    return [
        {
            "type": "function",
            "function": {
                "name": RISK_PLAN_TOOL_NAME,
                "description": "选择本地风险说明结构，不接收或生成风险事实。",
                "parameters": parameters,
            },
        }
    ]


def build_risk_plan_request(
    audience: str,
    *,
    model: str = DEFAULT_MODEL,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """Build a fact-free, single-meta-tool DeepSeek request."""
    from src.loadagent.exports.rule_risk_presentation import AUDIENCES, GROUP_CODES

    if audience not in AUDIENCES:
        raise ValueError("unsupported_audience")
    catalog = {
        "contract_version": "risk-explanation-plan-request-v1",
        "audience": audience,
        "allowed_group_codes": list(GROUP_CODES),
        "allowed_template_ids": [f"{name}_risk_group_v1" for name in AUDIENCES],
        "allowed_detail_levels": ["brief", "standard", "detailed"],
    }
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": RISK_PLAN_SYSTEM_MESSAGE},
            {
                "role": "user",
                "content": json.dumps(catalog, ensure_ascii=False, sort_keys=True),
            },
        ],
        "tools": risk_plan_tool_schema(),
        "tool_choice": {
            "type": "function",
            "function": {"name": RISK_PLAN_TOOL_NAME},
        },
        "temperature": 0,
        "stream": False,
        "timeout": int(timeout_seconds),
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def _parse_risk_plan_arguments(response: Any) -> dict:
    choices = getattr(response, "choices", None)
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("risk_plan_provider_choice_invalid")
    message = getattr(choices[0], "message", None)
    if message is None:
        raise ValueError("risk_plan_provider_message_missing")
    if str(getattr(message, "content", None) or "").strip():
        raise ValueError("risk_plan_provider_text_forbidden")
    if str(getattr(message, "reasoning_content", None) or "").strip():
        raise ValueError("risk_plan_provider_reasoning_forbidden")
    calls = getattr(message, "tool_calls", None)
    if not isinstance(calls, list) or len(calls) != 1:
        raise ValueError("risk_plan_provider_tool_count_invalid")
    function = getattr(calls[0], "function", None)
    if str(getattr(function, "name", "")) != RISK_PLAN_TOOL_NAME:
        raise ValueError("risk_plan_provider_tool_invalid")
    try:
        arguments = json.loads(getattr(function, "arguments", ""))
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("risk_plan_provider_arguments_invalid") from exc
    if not isinstance(arguments, dict):
        raise ValueError("risk_plan_provider_arguments_invalid")
    return arguments


class DeepSeekExplanationProvider:
    """Return only a risk layout plan; final wording always stays local."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        secrets: Mapping[str, Any] | None = None,
        model: str = DEFAULT_MODEL,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        client: Any = None,
        business_fact_access: bool = True,
    ):
        self.model = model
        self.timeout_seconds = int(timeout_seconds)
        self.max_retries = int(max_retries)
        self.business_fact_access = bool(business_fact_access)
        self.api_key = (api_key or resolve_deepseek_api_key(secrets)).strip()
        self.client = client
        if self.client is None and self.api_key and OpenAI is not None:
            self.client = OpenAI(
                **build_deepseek_client_options(
                    self.api_key,
                    timeout_seconds=self.timeout_seconds,
                    max_retries=self.max_retries,
                )
            )

    @property
    def available(self) -> bool:
        return self.client is not None

    def propose_risk_plan(self, audience: str) -> Mapping[str, Any]:
        if self.client is None:
            raise RuntimeError("deepseek_explanation_unavailable")
        request = build_risk_plan_request(
            audience,
            model=self.model,
            timeout_seconds=self.timeout_seconds,
        )
        response = self.client.chat.completions.create(**request)
        return _parse_risk_plan_arguments(response)
