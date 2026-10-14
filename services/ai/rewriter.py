"""Turn the client's short request into a precise English edit instruction.

Clients type one or two Russian words ("Кроп", "Черные волосы"). FLUX.2 klein reads English
far better and needs the look spelled out: a bare "crop" gives it nothing to draw. A small
chat model on the same Cloudflare account does the translation and the spelling out.

Rewriting is best effort: any failure returns ``None`` and the client's words go as they are.
"""
from __future__ import annotations

from typing import Protocol

import httpx

from core.config import settings
from services.logging import get_logger

log = get_logger(__name__)

MAX_OUTPUT = 600

SYSTEM_PROMPT = """You write instructions for an AI photo editor used by beauty salons \
(haircuts, hair colour, styling, beards, brows, lashes, make-up, nails).

The client describes in a few words, usually in Russian, how they want to look. Rewrite it as \
ONE English edit instruction that names the change and describes the target look concretely: \
length, shape, texture, parting, fringe, exact colour shade, finish. Use standard salon terms.

Rules:
- Only describe the requested change. Never describe the person, face or background.
- If the request is vague (e.g. "волосы", "причёска"), pick the most likely tasteful \
interpretation and describe it concretely.
- If reference images are provided, say "the hairstyle/colour/look from the reference images" \
instead of inventing one, unless the client named it.
- Fix typos. At most 60 words. Answer with the instruction only: no quotes, no preface.

Examples:
Кроп -> Change the hairstyle to a short textured crop haircut: short faded sides, choppy \
textured hair on top about 3-5 cm long, and a short straight fringe falling forward onto the \
forehead.
Черные волосы -> Recolour the hair to natural jet black with a soft glossy shine, keeping the \
current haircut, length and texture.
Каре блонд -> Change the hairstyle to a chin-length classic bob with a straight blunt cut, \
coloured cool platinum blonde."""


class PromptRewriter(Protocol):
    def rewrite(self, prompt: str, references: int) -> str | None:
        """An English edit instruction, or ``None`` when rewriting is not possible."""
        ...


class CloudflarePromptRewriter:
    """A Workers AI chat model; shares the account (and free allowance) with image edits."""

    def __init__(self, account_id: str, api_token: str, model: str, timeout: float = 30.0) -> None:
        self._url = (
            f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
        )
        self._headers = {"Authorization": f"Bearer {api_token}"}
        self._http = httpx.Client(timeout=timeout)

    def rewrite(self, prompt: str, references: int) -> str | None:
        user = prompt if not references else f"{prompt}\n(reference images provided: {references})"
        payload = {
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
            "max_tokens": 200,
            "temperature": 0.2,
        }
        try:
            resp = self._http.post(self._url, headers=self._headers, json=payload)
            resp.raise_for_status()
            text = _answer(resp.json())
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError) as exc:
            log.warning("ai.prompt_rewrite_failed", error=str(exc))
            return None
        text = " ".join(text.split()).strip("\"'` ")
        return text[:MAX_OUTPUT] or None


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
