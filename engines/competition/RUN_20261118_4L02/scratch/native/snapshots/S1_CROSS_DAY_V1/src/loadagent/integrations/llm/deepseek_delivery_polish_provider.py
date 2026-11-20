"""DeepSeek adapter for fact-locked delivery-summary and report skeletons."""

from __future__ import annotations

import json
from typing import Any, Mapping

from src.loadagent.integrations.llm.deepseek_answer_plan import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT_SECONDS,
    build_deepseek_client_options,
    resolve_deepseek_api_key,
)

try:
    from openai import OpenAI
except Exception:  # pragma: no cover - optional runtime dependency
    OpenAI = None


DELIVERY_POLISH_TOOL_NAME = "emit_delivery_polish_skeleton"
DELIVERY_POLISH_SYSTEM_MESSAGE = (
    "你是 LoadAgent 的现场交底文案润色器，面向一线装车工人。"
    "你只能润色给出的占位符骨架，不能新增或改写任何事实。"
    "要求：短句、直接动作、少用术语；不得输出普通文本、数字、货物、车辆、"
    "坐标、规则、成本、批准或操作决定。"
    "必须只调用 emit_delivery_polish_skeleton，并完整保留每个占位符一次。"
)


def delivery_polish_tool_schema(payload: Mapping[str, Any]) -> list[dict]:
    kind = str(payload.get("report_kind") or "")
    version = str(payload.get("version") or "")
    return [
        {
            "type": "function",
            "function": {
                "name": DELIVERY_POLISH_TOOL_NAME,
                "description": "仅返回已润色的占位符骨架，不得包含业务事实。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "polished_skeleton": {"type": "string", "minLength": 24, "maxLength": 1600},
                    },
                    "required": ["polished_skeleton"],
                    "additionalProperties": False,
                },
            },
        }
    ]


def build_delivery_polish_request(
    payload: Mapping[str, Any],
    *,
    model: str = DEFAULT_MODEL,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    allowed = {"version", "report_kind", "allowed_placeholders", "default_skeleton"}
    sanitized = {key: payload[key] for key in allowed if key in payload}
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": DELIVERY_POLISH_SYSTEM_MESSAGE},
            {"role": "user", "content": json.dumps(sanitized, ensure_ascii=False, sort_keys=True)},
        ],
        "tools": delivery_polish_tool_schema(payload),
        "tool_choice": {"type": "function", "function": {"name": DELIVERY_POLISH_TOOL_NAME}},
        "temperature": 0,
        "stream": False,
        "timeout": timeout_seconds,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


REPORT_POLISH_TOOL_NAME = "emit_report_polish_sections"
REPORT_POLISH_SYSTEM_MESSAGE = (
    "你是 LoadAgent 的整份报告通俗润色器，面向一线装车工人。"
    "你可以读取给出的完整 Decision Package 和事实上下文，但只能润色报告骨架。"
    "所有数字、车辆编号、货物编号、坐标、规则编号、百分比和状态必须保留为占位符。"
    "禁止输出普通文本之外的事实值、新增事实、发车批准、安全承诺或操作决定。"
    "必须只调用 emit_report_polish_sections，并完整保留每个 section 的全部占位符一次。"
)


def report_polish_tool_schema() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": REPORT_POLISH_TOOL_NAME,
                "description": "返回 8 段报告的人话骨架，占位符必须完整保留。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sections": {
                            "type": "object",
                            "description": "section_id 到 polished_skeleton 的映射",
                        },
                    },
                    "required": ["sections"],
                    "additionalProperties": False,
                },
            },
        }
    ]


def build_report_polish_request(
    payload: Mapping[str, Any],
    *,
    model: str = DEFAULT_MODEL,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    allowed = {"version", "sections", "fact_context", "decision_package", "raw_inputs"}
    sanitized = {key: payload[key] for key in allowed if key in payload}
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": REPORT_POLISH_SYSTEM_MESSAGE},
            {"role": "user", "content": json.dumps(sanitized, ensure_ascii=False, sort_keys=True)},
        ],
        "tools": report_polish_tool_schema(),
        "tool_choice": {"type": "function", "function": {"name": REPORT_POLISH_TOOL_NAME}},
        "temperature": 0,
        "stream": False,
        "timeout": timeout_seconds,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def report_polish_arguments_from_response(response: Any) -> Mapping[str, Any]:
    choices = getattr(response, "choices", None)
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("provider_choice_invalid")
    message = getattr(choices[0], "message", None)
    if (
        message is None
        or str(getattr(message, "content", None) or "").strip()
        or str(getattr(message, "reasoning_content", None) or "").strip()
    ):
        raise ValueError("provider_message_invalid")
    calls = getattr(message, "tool_calls", None)
    if not isinstance(calls, list) or len(calls) != 1:
        raise ValueError("provider_tool_count_invalid")
    function = getattr(calls[0], "function", None)
    if (
        getattr(calls[0], "type", "function") != "function"
        or str(getattr(function, "name", "")) != REPORT_POLISH_TOOL_NAME
    ):
        raise ValueError("provider_tool_invalid")
    try:
        arguments = json.loads(getattr(function, "arguments", ""))
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("provider_arguments_invalid") from exc
    if not isinstance(arguments, dict):
        raise ValueError("provider_arguments_invalid")
    return arguments


class DeepSeekDeliveryPolishProvider:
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
        self.api_key = (api_key or resolve_deepseek_api_key(secrets)).strip()
        self.business_fact_access = bool(business_fact_access)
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

    def propose_delivery_polish(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if self.client is None:
            raise RuntimeError("deepseek_unavailable")
        response = self.client.chat.completions.create(
            **build_delivery_polish_request(
                payload, model=self.model, timeout_seconds=self.timeout_seconds
            )
        )
        choices = getattr(response, "choices", None)
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError("provider_choice_invalid")
        message = getattr(choices[0], "message", None)
        if (
            message is None
            or str(getattr(message, "content", None) or "").strip()
            or str(getattr(message, "reasoning_content", None) or "").strip()
        ):
            raise ValueError("provider_message_invalid")
        calls = getattr(message, "tool_calls", None)
        if not isinstance(calls, list) or len(calls) != 1:
            raise ValueError("provider_tool_count_invalid")
        function = getattr(calls[0], "function", None)
        if (
            getattr(calls[0], "type", "function") != "function"
            or str(getattr(function, "name", "")) != DELIVERY_POLISH_TOOL_NAME
        ):
            raise ValueError("provider_tool_invalid")
        try:
            arguments = json.loads(getattr(function, "arguments", ""))
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("provider_arguments_invalid") from exc
        if not isinstance(arguments, dict):
            raise ValueError("provider_arguments_invalid")
        return arguments

    def _call_report_polish(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if not self.business_fact_access:
            raise RuntimeError("business_fact_access_disabled")
        if self.client is None:
            raise RuntimeError("deepseek_unavailable")
        response = self.client.chat.completions.create(
            **build_report_polish_request(
                payload, model=self.model, timeout_seconds=self.timeout_seconds
            )
        )
        return report_polish_arguments_from_response(response)

    def propose_report_polish(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return self._call_report_polish(payload)
