"""Ports of the AI domain: image generation, prompt rewriting, face-region parsing and chat."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class GeneratedImage:
    data: bytes
    cost: Decimal


class ImageProvider(ABC):
    """An image-generation backend (a hosted API: Cloudflare, OpenAI, ...)."""

    #: Runs on a free allowance; skipped when the caller asks for a paid model.
    free_tier: bool = False

    @abstractmethod
    def generate(
        self, prompt: str, source_image: bytes | None, references: Sequence[bytes] = ()
    ) -> GeneratedImage:
        """``references`` are extra photos (a look to copy); used only with a source photo."""


class PromptRewriter(ABC):
    @abstractmethod
    def rewrite(self, prompt: str) -> str | None:
        """An English translation of ``prompt``, or ``None`` when it cannot be trusted."""


class RegionParser(ABC):
    @abstractmethod
    def parse(self, image: bytes) -> bytes:
        """PNG label map (see ``guard.LABELS``) of the same size as ``image``."""


class TextModel(ABC):
    """A hosted chat model that answers with one JSON object (used by the Telegram assistant)."""

    @abstractmethod
    def complete_json(self, system: str, user: str) -> dict[str, Any] | None:
        """The answer parsed as a JSON object; ``None`` when the model is unavailable or its
        answer is not a JSON object. Never raises for provider trouble."""
