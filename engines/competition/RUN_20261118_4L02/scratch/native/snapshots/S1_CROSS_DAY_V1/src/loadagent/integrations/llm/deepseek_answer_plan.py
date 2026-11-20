"""Optional DeepSeek provider for constrained query intent and expression plans."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping

try:
    from openai import OpenAI
except Exception:  # pragma: no cover - optional runtime dependency
    OpenAI = None

try:
    import tomli as _tomli
except Exception:  # pragma: no cover - optional runtime dependency
    _tomli = None


DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-v4-flash"
DEFAULT_TIMEOUT_SECONDS = 12
# One bounded retry by default so transient network/5xx blips do not silently
# degrade to the local template. Callers that require strictly no retry pass
# max_retries=0 explicitly.
DEFAULT_MAX_RETRIES = 1
DISABLE_PROJECT_SECRETS_ENV = "LOADAGENT_DISABLE_PROJECT_SECRETS"
EXPRESSION_TOOL_NAME = "emit_expression_plan"
EXPRESSION_PLAN_VERSION = "expression-plan-v2"
INTENT_TOOL_NAME = "select_read_only_query"
QUERY_INTENT_VERSION = "query-intent-v1"


def build_deepseek_client_options(
    api_key: str,
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> dict[str, Any]:
    """Return the shared bounded OpenAI-client options for DeepSeek."""
    timeout = int(timeout_seconds)
    retries = int(max_retries)
    if timeout <= 0:
        raise ValueError("deepseek_timeout_must_be_positive")
    if retries < 0:
        raise ValueError("deepseek_max_retries_must_be_non_negative")
    return {
        "api_key": str(api_key).strip(),
        "base_url": DEEPSEEK_BASE_URL,
        "timeout": timeout,
        "max_retries": retries,
    }


EXPRESSION_SYSTEM_MESSAGE = (
    "你是 LoadAgent 的表达计划选择器。业务事实、业务结论、动作选择和最终中文均由本地程序负责。"
    "你只能调用 emit_expression_plan，从输入给出的白名单模板中选择句子模板并排列顺序。"
    "禁止输出普通文本、事实值、实体、数字、因果关系、风险、动作、人工复核标记或审批结论。"
)

INTENT_SYSTEM_MESSAGE = (
    "你是 LoadAgent 装车配载领域的员工问法理解器。你负责理解员工口语化、模糊的问法，"
    "从脱敏问题和给定线索中判断他想查询哪一类当前方案事实，"
    "并调用 select_read_only_query 返回白名单意图、白名单实体占位符和问题中明确出现的步骤号。"
    "用户问题已经脱敏，数字和敏感信息已替换；你不能据此推断或生成任何业务事实。"
    "禁止输出普通文本、业务事实、业务数值、风险结论、因果结论、操作动作、坐标、审批或发车意见。"
    "不确定时必须选择 unsupported。"
)


def intent_tool_schemas(payload: Mapping[str, Any]) -> list[dict]:
    intents = [str(item) for item in payload.get("allowed_intents", ())]
    entity_refs = [str(item) for item in payload.get("allowed_entity_refs", ())]
    return [
        {
            "type": "function",
            "function": {
                "name": INTENT_TOOL_NAME,
                "description": "只选择一个只读查询意图和已脱敏实体引用，不回答业务问题。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "version": {"type": "string", "enum": [QUERY_INTENT_VERSION]},
                        "intent": {"type": "string", "enum": intents},
                        "entity_ref": {"type": "string", "enum": entity_refs},
                        "step_no": {"type": ["integer", "null"], "minimum": 1, "maximum": 100000},
                    },
                    "required": ["version", "intent", "entity_ref", "step_no"],
                    "additionalProperties": False,
                },
            },
        }
    ]


def build_intent_request(
    payload: Mapping[str, Any],
    *,
    model: str = DEFAULT_MODEL,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    sanitized = {
        key: payload[key]
        for key in ("question", "allowed_intents", "allowed_entity_refs")
        if key in payload
    }
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": INTENT_SYSTEM_MESSAGE},
            {"role": "user", "content": json.dumps(sanitized, ensure_ascii=False, sort_keys=True)},
        ],
        "tools": intent_tool_schemas(payload),
        "tool_choice": {"type": "function", "function": {"name": INTENT_TOOL_NAME}},
        "temperature": 0,
        "stream": False,
        "timeout": timeout_seconds,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def expression_tool_schemas(payload: Mapping[str, Any]) -> list[dict]:
    """Return the exact ExpressionPlan schema scoped to one sanitized request."""
    allowed = [str(item) for item in payload.get("allowed_template_ids", ())]
    roles = [str(item) for item in payload.get("available_fact_roles", ())]
    tone = str(payload.get("tone") or "worker_plain")
    return [
        {
            "type": "function",
            "function": {
                "name": EXPRESSION_TOOL_NAME,
                "description": "选择本地渲染器允许的句子模板及顺序；不得提供任何业务文字或事实值。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "version": {"type": "string", "enum": [EXPRESSION_PLAN_VERSION]},
                        "sentence_plans": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 8,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "template_id": {"type": "string", "enum": allowed},
                                    "fact_roles": {
                                        "type": "array",
                                        "items": {"type": "string", "enum": roles},
                                        "uniqueItems": True,
                                    },
                                },
                                "required": ["template_id", "fact_roles"],
                                "additionalProperties": False,
                            },
                        },
                        "tone": {"type": "string", "enum": [tone]},
                        "sentence_style": {"type": "string", "enum": ["brief"]},
                    },
                    "required": ["version", "sentence_plans", "tone", "sentence_style"],
                    "additionalProperties": False,
                },
            },
        }
    ]


def build_expression_request(
    payload: Mapping[str, Any],
    *,
    validation_error_codes: tuple[str, ...] = (),
    model: str = DEFAULT_MODEL,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """Build a value-free request; retries receive codes, never prior output."""
    allowed_input_keys = {
        "question",
        "intent",
        "audience",
        "tone",
        "available_fact_roles",
        "allowed_template_ids",
        "required_template_ids",
        "sentence_style",
    }
    sanitized = {key: payload[key] for key in allowed_input_keys if key in payload}
    if validation_error_codes:
        sanitized["validation_error_codes"] = list(validation_error_codes)
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": EXPRESSION_SYSTEM_MESSAGE},
            {"role": "user", "content": json.dumps(sanitized, ensure_ascii=False, sort_keys=True)},
        ],
        "tools": expression_tool_schemas(payload),
        "tool_choice": {"type": "function", "function": {"name": EXPRESSION_TOOL_NAME}},
        "temperature": 0,
        "stream": False,
        "timeout": timeout_seconds,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def _project_secrets_key() -> str:
    if _tomli is None:
        return ""
    root = Path(__file__).resolve().parents[4]
    secrets_file = root / ".streamlit" / "secrets.toml"
    if not secrets_file.is_file():
        return ""
    try:
        data = _tomli.loads(secrets_file.read_text(encoding="utf-8"))
    except Exception:
        return ""
    value = data.get("DEEPSEEK_API_KEY")
    if isinstance(value, str) and value.strip():
        return value.strip()
    llm = data.get("llm")
    if isinstance(llm, dict):
        value = llm.get("DEEPSEEK_API_KEY")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def resolve_deepseek_api_key(secrets: Mapping[str, Any] | None = None) -> str:
    """Resolve environment credentials first, then the project secrets file."""
    del secrets  # retained solely for source compatibility with historical callers
    environment_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if environment_key:
        return environment_key
    project_secrets_disabled = os.environ.get(DISABLE_PROJECT_SECRETS_ENV, "").strip().lower()
    if project_secrets_disabled in {"1", "true", "yes", "on"}:
        return ""
    return _project_secrets_key().strip()


GROUNDED_LOOKUP_TOOL_NAME = "lookup_plan_fact"
GROUNDED_ANSWER_TOOL_NAME = "answer_worker_question"
GROUNDED_LOOKUP_VERSION = "grounded-lookup-v1"
GROUNDED_ANSWER_VERSION = "grounded-answer-v1"
GROUNDED_LOOKUP_SYSTEM_MESSAGE = (
    "你是 LoadAgent 装车方案寻找员，面向一线装车工人。"
    "你可以读取完整 Decision Package 和原始方案数据，但只能调用 lookup_plan_fact 选择要查询的只读事实。"
    "必须使用白名单 query_kind；实体编号必须来自问题或方案中真实存在的编号。"
    "禁止输出普通文本、答案、风险结论、发车批准或操作动作。"
)
GROUNDED_ANSWER_SYSTEM_MESSAGE = (
    "你是 LoadAgent 装车方案通俗回答员，面向一线装车工人。"
    "你只能依据工具返回的真实查询结果和完整 Decision Package 回答当前方案。"
    "禁止编造货物、车辆、坐标、数量、规则、状态或风险。"
    "必须调用 answer_worker_question 返回 answer 和 evidence_refs。"
    "evidence_refs 只能引用工具返回的 evidence 键或 Decision Package 中的真实字段路径。"
    "不知道或查不到时如实说明，不得猜测；不得批准发车、修改方案、关闭规则。"
)


def grounded_lookup_tool_schema(payload: Mapping[str, Any]) -> list[dict]:
    allowed = [str(item) for item in payload.get("allowed_query_kinds", ())]
    return [
        {
            "type": "function",
            "function": {
                "name": GROUNDED_LOOKUP_TOOL_NAME,
                "description": "选择只读查询，不回答业务问题。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "version": {"type": "string", "enum": [GROUNDED_LOOKUP_VERSION]},
                        "query_kind": {"type": "string", "enum": allowed},
                        "entity_ref": {"type": ["string", "null"], "maxLength": 256},
                        "step_no": {"type": ["integer", "null"], "minimum": 1, "maximum": 1000000},
                    },
                    "required": ["version", "query_kind", "entity_ref", "step_no"],
                    "additionalProperties": False,
                },
            },
        }
    ]


def build_grounded_lookup_request(
    payload: Mapping[str, Any],
    *,
    model: str = DEFAULT_MODEL,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    sanitized = {
        key: payload[key]
        for key in ("question", "audience", "allowed_query_kinds", "decision_package", "raw_inputs")
        if key in payload
    }
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": GROUNDED_LOOKUP_SYSTEM_MESSAGE},
            {"role": "user", "content": json.dumps(sanitized, ensure_ascii=False, sort_keys=True)},
        ],
        "tools": grounded_lookup_tool_schema(payload),
        "tool_choice": {"type": "function", "function": {"name": GROUNDED_LOOKUP_TOOL_NAME}},
        "temperature": 0,
        "stream": False,
        "timeout": timeout_seconds,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def grounded_answer_tool_schema() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": GROUNDED_ANSWER_TOOL_NAME,
                "description": "返回通俗中文回答和证据引用。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "answer": {"type": "string", "minLength": 1, "maxLength": 4000},
                        "evidence_refs": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 200,
                        },
                    },
                    "required": ["answer", "evidence_refs"],
                    "additionalProperties": False,
                },
            },
        }
    ]


def build_grounded_answer_request(
    payload: Mapping[str, Any],
    *,
    model: str = DEFAULT_MODEL,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    sanitized = {
        key: payload[key]
        for key in ("question", "audience", "lookup_results", "decision_package", "raw_inputs")
        if key in payload
    }
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": GROUNDED_ANSWER_SYSTEM_MESSAGE},
            {"role": "user", "content": json.dumps(sanitized, ensure_ascii=False, sort_keys=True)},
        ],
        "tools": grounded_answer_tool_schema(),
        "tool_choice": {"type": "function", "function": {"name": GROUNDED_ANSWER_TOOL_NAME}},
        "temperature": 0,
        "stream": False,
        "timeout": timeout_seconds,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


class DeepSeekExpressionPlanProvider:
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

    def _call_structured_tool(
        self, request: Mapping[str, Any], expected_tool_name: str
    ) -> Mapping[str, Any]:
        response = self.client.chat.completions.create(**dict(request))
        choices = getattr(response, "choices", None)
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError("provider_choice_invalid")
        message = getattr(choices[0], "message", None)
        if message is None:
            raise ValueError("provider_message_missing")
        if str(getattr(message, "content", None) or "").strip():
            raise ValueError("provider_final_text_forbidden")
        if str(getattr(message, "reasoning_content", None) or "").strip():
            raise ValueError("provider_reasoning_forbidden")
        calls = getattr(message, "tool_calls", None)
        if not isinstance(calls, list) or len(calls) != 1:
            raise ValueError("provider_tool_count_invalid")
        call = calls[0]
        if getattr(call, "type", "function") != "function":
            raise ValueError("provider_tool_invalid")
        function = getattr(call, "function", None)
        if str(getattr(function, "name", "")) != expected_tool_name:
            raise ValueError("provider_tool_invalid")
        try:
            arguments = json.loads(getattr(function, "arguments", ""))
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("provider_arguments_invalid") from exc
        if not isinstance(arguments, dict):
            raise ValueError("provider_arguments_invalid")
        return arguments

    def classify_question(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if self.client is None:
            raise RuntimeError("deepseek_unavailable")
        request = build_intent_request(
            payload,
            model=self.model,
            timeout_seconds=self.timeout_seconds,
        )
        return self._call_structured_tool(request, INTENT_TOOL_NAME)

    def propose_expression_plan(
        self,
        payload: Mapping[str, Any],
        validation_error_codes: tuple[str, ...] = (),
    ) -> Mapping[str, Any]:
        if self.client is None:
            raise RuntimeError("deepseek_unavailable")
        request = build_expression_request(
            payload,
            validation_error_codes=validation_error_codes,
            model=self.model,
            timeout_seconds=self.timeout_seconds,
        )
        return self._call_structured_tool(request, EXPRESSION_TOOL_NAME)

    def _call_lookup_plan(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        response = self.client.chat.completions.create(**dict(request))
        choices = getattr(response, "choices", None)
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError("provider_choice_invalid")
        message = getattr(choices[0], "message", None)
        if message is None:
            raise ValueError("provider_message_missing")
        if str(getattr(message, "content", None) or "").strip():
            raise ValueError("provider_final_text_forbidden")
        if str(getattr(message, "reasoning_content", None) or "").strip():
            raise ValueError("provider_reasoning_forbidden")
        calls = getattr(message, "tool_calls", None)
        if not isinstance(calls, list) or not calls:
            raise ValueError("provider_tool_count_invalid")
        lookups = []
        for call in calls:
            if getattr(call, "type", "function") != "function":
                raise ValueError("provider_tool_invalid")
            function = getattr(call, "function", None)
            if str(getattr(function, "name", "")) != GROUNDED_LOOKUP_TOOL_NAME:
                raise ValueError("provider_tool_invalid")
            try:
                arguments = json.loads(getattr(function, "arguments", ""))
            except (TypeError, json.JSONDecodeError) as exc:
                raise ValueError("provider_arguments_invalid") from exc
            if not isinstance(arguments, dict):
                raise ValueError("provider_arguments_invalid")
            lookups.append(arguments)
        return {"lookups": lookups}

    def propose_lookup_plan(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if not self.business_fact_access:
            raise RuntimeError("business_fact_access_disabled")
        if self.client is None:
            raise RuntimeError("deepseek_unavailable")
        request = build_grounded_lookup_request(
            payload, model=self.model, timeout_seconds=self.timeout_seconds
        )
        return self._call_lookup_plan(request)

    def propose_grounded_answer(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if self.client is None:
            raise RuntimeError("deepseek_unavailable")
        request = build_grounded_answer_request(
            payload, model=self.model, timeout_seconds=self.timeout_seconds
        )
        return self._call_structured_tool(request, GROUNDED_ANSWER_TOOL_NAME)


# Import compatibility: routing is limited to one validated read-only intent.
DeepSeekAnswerPlanProvider = DeepSeekExpressionPlanProvider
