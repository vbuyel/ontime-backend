"""The global daily cap that protects the providers' free allowance."""
from __future__ import annotations

from datetime import UTC, datetime

from core.config import settings

from .base import AbstractAiCapacity
from .ports import ImageProvider
from .provider import FallbackProvider
from .repository import AbstractAiRepository


class AiCapacity(AbstractAiCapacity):
    def __init__(self, store: AbstractAiRepository, provider: ImageProvider) -> None:
        self._store = store
        self._provider = provider

    def free_tier_exhausted(self) -> bool:
        limit = settings.ai_global_daily_limit
        if not limit:
            return False
        day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        # Approximate on purpose: a few parallel requests may overshoot by a handful.
        return self._store.global_usage(day_start) >= limit

    def available(self) -> bool:
        return not (self.free_tier_exhausted() and not self._has_non_free_provider())

    def _has_non_free_provider(self) -> bool:
        if isinstance(self._provider, FallbackProvider):
            return self._provider.has_non_free
        return not self._provider.free_tier
