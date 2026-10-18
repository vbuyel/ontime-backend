"""Shared bits of the Cloudflare Workers AI REST API."""
from __future__ import annotations

from typing import Any


def run_url(account_id: str, model: str) -> str:
    return f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"


def chat_answer(body: dict[str, Any]) -> str:
    """The text of a chat answer (raises ``KeyError`` / ``TypeError`` on another shape)."""
    result = body["result"]
    # Classic Workers AI models answer ``response``; OpenAI-compatible ones ``choices``.
    if isinstance(result.get("response"), str):
        return str(result["response"])
    return str(result["choices"][0]["message"]["content"])
