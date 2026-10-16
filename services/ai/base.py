"""Abstract classes of the AI studio."""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from typing import Any

from services.ai.models import Generation, GenerationCreate
from services.shared.base_service import BaseService


class AbstractAiService(BaseService):
    """What a customer does in the AI studio."""

    @abstractmethod
    def status(self, customer_id: str) -> dict[str, Any]: ...

    @abstractmethod
    def upload_url(self, customer_id: str, content_type: str) -> dict[str, Any]: ...

    @abstractmethod
    def create(self, customer_id: str, data: GenerationCreate) -> Generation:
        """Queue a generation (the worker produces it)."""

    @abstractmethod
    def get(self, customer_id: str, generation_id: str) -> Generation: ...


class AbstractAiSubscriptionService(BaseService):
    """The customer's AI subscription (Stripe Checkout; status mirrored from webhooks)."""

    @abstractmethod
    def subscription_checkout(self, customer_id: str) -> str: ...

    @abstractmethod
    def has_access(self, customer_id: uuid.UUID) -> bool: ...


class AbstractGenerationWorker(BaseService):
    @abstractmethod
    def process_queue(self, limit: int = 5) -> int:
        """Produce up to *limit* queued generations; returns how many were handled."""


class AbstractAiCapacity(ABC):
    """The shared free allowance of the image providers."""

    @abstractmethod
    def free_tier_exhausted(self) -> bool: ...

    @abstractmethod
    def available(self) -> bool:
        """``False`` when the free allowance is gone and no paid provider can take over."""
