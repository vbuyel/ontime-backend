# OpenAI-compatible chat completions (checked 2026-10-19):
#   Gemini: base_url https://generativelanguage.googleapis.com/v1beta/openai/, `tools` + `tool_choice` supported.
#   Groq:   base_url https://api.groq.com/openai/v1, every hosted model supports tool use.
# Response: choices[0].message {content, tool_calls: [{id, type: "function", function: {name, arguments}}]}.
# Gemini 3 attaches thought signatures to tool calls; they must come back unchanged, so tool calls are echoed verbatim.
from typing import Any

from openai import APIError, OpenAI

from app.domain.errors import AssistantUnavailable
from app.domain.ports import LLMClient, LLMReply, ToolCall


class OpenAICompatLLM(LLMClient):
    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        # The SDK refuses an empty key at construction; with no key every request fails → AssistantUnavailable.
        self.client = OpenAI(base_url=base_url, api_key=api_key or "unset", timeout=30, max_retries=1)
        self.model = model

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply:
        try:
            completion = self.client.chat.completions.create(model=self.model, messages=messages, tools=tools)
        except APIError as error:
            raise AssistantUnavailable from error
        message = completion.choices[0].message
        calls = [call for call in message.tool_calls or [] if call.type == "function"]
        turn: dict[str, Any] = {"role": "assistant", "content": message.content}
        if calls:
            turn["tool_calls"] = [call.model_dump(exclude_none=True) for call in calls]
        return LLMReply(
            text=message.content or "",
            tool_calls=[ToolCall(call.id, call.function.name, call.function.arguments) for call in calls],
            message=turn,
        )
