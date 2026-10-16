"""AI studio storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime, timedelta
from decimal import Decimal

from services.ai.records import (
    AiCustomerRecord,
    AiSubscriptionRecord,
    AiUsageRecord,
    GenerationQuota,
    GenerationRecord,
    NewGeneration,
)
from services.shared.base_repository import BaseRepository


class AbstractAiRepository(BaseRepository):
    """AI studio storage. Implemented by ``database.repositories.ai.SqlAiRepository``."""

    @abstractmethod
    def upsert_subscription(
        self,
        customer_id: uuid.UUID,
        stripe_subscription_id: str,
        status: str,
        current_period_end: datetime | None,
    ) -> None:
        ...

    @abstractmethod
    def active_subscription(self, customer_id: uuid.UUID) -> AiSubscriptionRecord | None:
        ...

    @abstractmethod
    def customer_stripe(self, customer_id: uuid.UUID) -> AiCustomerRecord | None:
        ...

    @abstractmethod
    def set_customer_stripe_id(self, customer_id: uuid.UUID, stripe_id: str) -> str:
        ...

    @abstractmethod
    def create_generation(self, new: NewGeneration, quota: GenerationQuota) -> GenerationRecord:
        """Insert a queued job unless a quota is used up."""

    @abstractmethod
    def usage(self, customer_id: uuid.UUID, now: datetime) -> AiUsageRecord:
        ...

    @abstractmethod
    def global_usage(self, since: datetime) -> int:
        """Generations created since ``since`` across all customers (free-allowance budget)."""

    @abstractmethod
    def get_generation(self, generation_id: uuid.UUID) -> GenerationRecord | None:
        ...

    @abstractmethod
    def claim_queued(self, limit: int, stale_after: timedelta) -> list[GenerationRecord]:
        """Take queued jobs (and reclaim ones stuck ``running`` after a crash)."""

    @abstractmethod
    def finish(
        self,
        generation_id: uuid.UUID,
        *,
        status: str,
        storage_key: str | None = None,
        error: str | None = None,
        cost: Decimal = Decimal("0"),
    ) -> None:
        ...
