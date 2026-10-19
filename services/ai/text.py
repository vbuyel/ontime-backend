"""Hosted chat models behind ``TextModel`` (Cloudflare Workers AI, OpenAI)."""
from __future__ import annotations

import json
from typing import Any

import httpx

from core.config import settings
from services.ai.cloudflare import chat_answer, run_url
from services.ai.ports import TextModel
from services.logging import get_logger

log = get_logger(__name__)

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
MAX_TOKENS = 400
# What the assistant is shown is short; a longer answer is not a JSON object we asked for.
MAX_ANSWER_CHARS = 4000


def parse_json_object(answer: str) -> dict[str, Any] | None:
    """The first JSON object in *answer* (models wrap it in prose or code fences)."""
    start = answer.find("{")
    if start < 0 or len(answer) > MAX_ANSWER_CHARS:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(answer[start:])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _messages(system: str, user: str) -> list[dict[str, str]]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


class CloudflareTextModel(TextModel):
    def __init__(self, account_id: str, api_token: str, model: str, timeout: float = 30.0) -> None:
        self._url = run_url(account_id, model)
        self._headers = {"Authorization": f"Bearer {api_token}"}
        self._http = httpx.Client(timeout=timeout)

    def complete_json(self, system: str, user: str) -> dict[str, Any] | None:
        body = {"messages": _messages(system, user), "max_tokens": MAX_TOKENS, "temperature": 0}
        try:
            resp = self._http.post(self._url, headers=self._headers, json=body)
            resp.raise_for_status()
            return parse_json_object(chat_answer(resp.json()))
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError) as exc:
            log.warning("ai.text_model_failed", provider="cloudflare", error=type(exc).__name__)
            return None


class OpenAITextModel(TextModel):
    def __init__(self, api_key: str, model: str, timeout: float = 30.0) -> None:
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._model = model
        self._http = httpx.Client(timeout=timeout)

    def complete_json(self, system: str, user: str) -> dict[str, Any] | None:
        body = {
            "model": self._model,
            "messages": _messages(system, user),
            "max_tokens": MAX_TOKENS,
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        try:
            resp = self._http.post(OPENAI_CHAT_URL, headers=self._headers, json=body)
            resp.raise_for_status()
            return parse_json_object(str(resp.json()["choices"][0]["message"]["content"]))
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, IndexError) as exc:
            log.warning("ai.text_model_failed", provider="openai", error=type(exc).__name__)
            return None


class FallbackTextModel(TextModel):
    """Ask the models in order; the first usable answer wins."""

    def __init__(self, models: list[TextModel]) -> None:
        self._models = models

    def complete_json(self, system: str, user: str) -> dict[str, Any] | None:
        for model in self._models:
            answer = model.complete_json(system, user)
            if answer is not None:
                return answer
        return None


def build_text_model() -> TextModel | None:
    """Chat models from the same keys and ``AI_PROVIDER`` as the image providers."""
    wanted = settings.ai_provider.lower()
    models: dict[str, TextModel] = {}
    cloudflare = settings.cloudflare_account_id and settings.cloudflare_api_token
    if cloudflare and settings.cloudflare_text_model:
        models["cloudflare"] = CloudflareTextModel(
            settings.cloudflare_account_id,
            settings.cloudflare_api_token,
            settings.cloudflare_text_model,
        )
    if settings.openai_api_key:
        models["openai"] = OpenAITextModel(settings.openai_api_key, settings.openai_text_model)
    if wanted != "auto":
        return models.get(wanted)
    if not models:
        return None
    return FallbackTextModel(list(models.values()))
