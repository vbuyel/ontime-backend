"""Translate the client's short request into English for the image model, adding nothing.

Clients type one or two Russian words ("Кроп", "Черные волосы"). FLUX.2 klein reads English
far better, so a small chat model on the same Cloudflare account translates them. It must
only translate: every attribute it invented (length, shade, fringe) would be something the
client never asked for. ``is_faithful`` rejects an answer that grew beyond a translation.

Rewriting is best effort: any failure, or an unfaithful answer, returns ``None`` and the
client's words go as they are.
"""
from __future__ import annotations

from typing import Protocol

import httpx

from core.config import settings
from services.logging import get_logger

log = get_logger(__name__)

MAX_OUTPUT = 600
# An imperative is a few words longer than the original; this much slack covers "Change the
# ... to ...". An embellished answer (shape, length, shade) is far longer than this.
_WORDS_FACTOR = 2
_WORDS_SLACK = 6

SYSTEM_PROMPT = """You turn short requests for an AI photo editor used by beauty salons \
(haircuts, hair colour, styling, beards, brows, lashes, make-up, nails) into one English \
imperative edit instruction.

The client writes, usually in Russian, what they want changed. Say exactly that as a command \
("Change the ... to ...", "Make the ... ...") so the editor knows what to do and in which \
direction.

Rules:
- Keep exactly what the client wrote: do not add length, shape, shade, texture or any other \
detail they did not mention, and do not drop or soften any (dark stays dark, light stays \
light, short stays short).
- Name a style or a colour with its standard English salon term and nothing more.
- Do not describe the person, face or background.
- Fix obvious typos. Answer with the instruction only: no quotes, no preface, no explanation.

Examples:
Кроп -> Change the hairstyle to a crop haircut.
Черные волосы -> Change the hair colour to black.
Тёмный цвет волос -> Change the hair colour to dark.
Светлее -> Make the hair colour lighter.
Каре блонд -> Change the hairstyle to a blonde bob haircut.
Челка и розовый цвет -> Add a fringe and change the hair colour to pink."""


def is_faithful(original: str, rewritten: str) -> bool:
    """False when ``rewritten`` is much longer than ``original``: it was embellished."""
    allowed = len(original.split()) * _WORDS_FACTOR + _WORDS_SLACK
    return len(rewritten.split()) <= allowed


class PromptRewriter(Protocol):
    def rewrite(self, prompt: str) -> str | None:
        """An English translation of ``prompt``, or ``None`` when it cannot be trusted."""
        ...


class CloudflarePromptRewriter:
    """A Workers AI chat model; shares the account (and free allowance) with image edits."""

    def __init__(self, account_id: str, api_token: str, model: str, timeout: float = 30.0) -> None:
        self._url = (
            f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
        )
        self._headers = {"Authorization": f"Bearer {api_token}"}
        self._http = httpx.Client(timeout=timeout)

    def rewrite(self, prompt: str) -> str | None:
        payload = {
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 120,
            "temperature": 0,
        }
        try:
            resp = self._http.post(self._url, headers=self._headers, json=payload)
            resp.raise_for_status()
            text = _answer(resp.json())
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError) as exc:
            log.warning("ai.prompt_rewrite_failed", error=str(exc))
            return None
        text = " ".join(text.split()).strip("\"'` ")[:MAX_OUTPUT]
        if not text:
            return None
        if not is_faithful(prompt, text):
            log.warning("ai.prompt_rewrite_unfaithful", original=prompt, rewritten=text)
            return None
        return text


def build_rewriter() -> PromptRewriter | None:
    if not (
        settings.cloudflare_account_id
        and settings.cloudflare_api_token
        and settings.cloudflare_text_model
    ):
        return None
    return CloudflarePromptRewriter(
        settings.cloudflare_account_id,
        settings.cloudflare_api_token,
        settings.cloudflare_text_model,
    )


def _answer(body: dict) -> str:
    result = body["result"]
    # Classic Workers AI models answer ``response``; OpenAI-compatible ones ``choices``.
    if isinstance(result.get("response"), str):
        return result["response"]
    return result["choices"][0]["message"]["content"]
