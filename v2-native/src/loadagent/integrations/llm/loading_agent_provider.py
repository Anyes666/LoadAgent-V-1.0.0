"""Optional bounded provider, using the project's existing client and credentials seam."""

from .deepseek_answer_plan import DeepSeekExpressionPlanProvider


class LoadingExplanationProvider(DeepSeekExpressionPlanProvider):
    def propose_loading_answer(self, payload):
        if self.client is None:
            raise RuntimeError("loading_agent_provider_unavailable")
        import json

        schema = {
            "type": "object",
            "properties": {
                "version": {"type": "string", "enum": ["loading-agent-answer-v1"]},
                "query": {"type": "string", "enum": payload["allowed_queries"]},
                "claim_ids": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [c["claim_id"] for c in payload["available_claims"]],
                    },
                    "minItems": 1,
                },
                "style": {"type": "string", "enum": ["plain", "simple", "detail"]},
            },
            "required": ["version", "query", "claim_ids", "style"],
            "additionalProperties": False,
        }
        name = "explain_verified_loading_facts"
        request = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": "你是只读物流解释Agent。根据脱敏问题线索和受控事实目录选择相关查询与claims，连续追问参考previous_query。先说结论，再说明已有风险和人工检查；简单问法选simple。只能调用给定工具，禁止自由文本、新数字、原因、操作动作或发车授权。资料不足选择对应边界claim，不能把未知当通过。",
                },
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": "选择已验证事实，不修改业务。",
                        "parameters": schema,
                    },
                }
            ],
            "tool_choice": {"type": "function", "function": {"name": name}},
            "temperature": 0,
            "stream": False,
            "timeout": self.timeout_seconds,
            "extra_body": {"thinking": {"type": "disabled"}},
        }
        return self._call_structured_tool(request, name)


def configured_loading_provider(config, requested):
    if not requested:
        return None, None
    if config.get("enabled") is not True:
        return None, "LLM_NOT_ENABLED"
    if config.get("loading_agent_external_summary_allowed") is not True:
        return None, "LLM_EXTERNAL_SUMMARY_NOT_AUTHORIZED"
    provider = LoadingExplanationProvider(
        timeout_seconds=min(int(config.get("timeout_seconds", 20)), 30),
        max_retries=0,
        business_fact_access=True,
    )
    return (provider, None) if provider.available else (None, "LLM_NOT_CONFIGURED")
