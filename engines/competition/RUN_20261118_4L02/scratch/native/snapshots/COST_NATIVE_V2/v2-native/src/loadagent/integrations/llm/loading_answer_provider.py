"""Use the existing bounded provider for a constrained, anonymized claim plan."""

import json

from .deepseek_answer_plan import DeepSeekExpressionPlanProvider, DEFAULT_MODEL


class LoadingAnswerProvider(DeepSeekExpressionPlanProvider):
    def __init__(self, *, model=None, **kwargs):
        super().__init__(model=model or DEFAULT_MODEL, business_fact_access=False, **kwargs)

    def propose_loading_answer(self, payload):
        name = "select_loading_claims"
        properties = {
            "version": {"type": "string", "enum": ["loading-agent-answer-v1"]},
            "query": {"type": "string", "enum": [payload["expected_query"]]},
            "claim_ids": {
                "type": "array",
                "minItems": 1,
                "maxItems": len(payload["available_claims"]),
                "uniqueItems": True,
                "items": {
                    "type": "string",
                    "enum": [c["claim_id"] for c in payload["available_claims"]],
                },
            },
            "style": {"type": "string", "enum": ["plain", "simple", "detail"]},
        }
        return self._call_structured_tool(
            {
                "model": self.model,
                "messages": [
                    {
                        "role": "system",
                        "content": "你只选择已给出的证据claim。query必须等于expected_query；选择对应kind和boundary。必须只调用指定工具一次，返回一个完整对象，不能拆成多个工具调用。不能生成事实、原因、人工动作或放行决定。",
                    },
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": name,
                            "parameters": {
                                "type": "object",
                                "properties": properties,
                                "required": list(properties),
                                "additionalProperties": False,
                            },
                        },
                    }
                ],
                "tool_choice": {"type": "function", "function": {"name": name}},
                "parallel_tool_calls": False,
                "temperature": 0,
                "stream": False,
                "timeout": self.timeout_seconds,
                "extra_body": {"thinking": {"type": "disabled"}},
            },
            name,
        )
