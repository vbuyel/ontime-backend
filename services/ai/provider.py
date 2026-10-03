"""Image-generation providers."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

import httpx

from core.config import settings
from services.exceptions import ExternalServiceError

IMAGES_URL = "https://api.openai.com/v1/images"
# Rough per-image price used for cost accounting (the API does not return it).
ESTIMATED_COST = Decimal("0.0400")


class PromptRejected(Exception):
    """The provider's safety system refused the prompt/photo — retrying cannot help."""


@dataclass(frozen=True)
class GeneratedImage:
    data: bytes
    cost: Decimal


class ImageProvider(Protocol):
    def generate(self, prompt: str, source_image: bytes | None) -> GeneratedImage: ...


class OpenAIImageProvider:
    """Text-to-image (``/generations``) and photo-based edit (``/edits``)."""

    def __init__(self, api_key: str, model: str, timeout: float = 120.0) -> None:
        self._key = api_key
        self._model = model
        self._http = httpx.Client(timeout=timeout)

    def generate(self, prompt: str, source_image: bytes | None) -> GeneratedImage:
        headers = {"Authorization": f"Bearer {self._key}"}
        try:
            if source_image is None:
                resp = self._http.post(
                    f"{IMAGES_URL}/generations",
                    headers=headers,
                    json={"model": self._model, "prompt": prompt, "size": "1024x1024", "n": 1},
                )
            else:
                resp = self._http.post(
                    f"{IMAGES_URL}/edits",
                    headers=headers,
                    data={"model": self._model, "prompt": prompt, "n": "1"},
                    files={"image": ("source.png", source_image)},
                )
        except httpx.HTTPError as exc:
            raise ExternalServiceError("Image provider unreachable") from exc
        if resp.status_code == 400 and "safety" in resp.text.lower():
            raise PromptRejected(resp.text[:200])
        if resp.status_code != 200:
            raise ExternalServiceError(f"Image provider answered {resp.status_code}")
        item = resp.json()["data"][0]
        if "b64_json" in item:
            return GeneratedImage(base64.b64decode(item["b64_json"]), ESTIMATED_COST)
        raise ExternalServiceError("Unexpected provider response")


class UnconfiguredProvider:
    def generate(self, prompt: str, source_image: bytes | None) -> GeneratedImage:
        raise ExternalServiceError("AI provider is not configured")


def build_provider() -> ImageProvider:
    if settings.openai_api_key:
        return OpenAIImageProvider(settings.openai_api_key, settings.ai_image_model)
    return UnconfiguredProvider()
