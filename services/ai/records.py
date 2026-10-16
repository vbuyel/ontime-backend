"""Values returned by the AI repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class AiSubscriptionRecord(BaseRecord):
    status: str
    current_period_end: datetime | None


@dataclass(frozen=True, kw_only=True)
class AiCustomerRecord(BaseRecord):
    stripe_customer_id: str | None
    email: str | None
    name: str


@dataclass(frozen=True, kw_only=True)
class AiUsageRecord(BaseRecord):
    used_this_month: int
    used_today: int


@dataclass(frozen=True, kw_only=True)
class GenerationRecord(BaseRecord):
    id: uuid.UUID
    customer_id: uuid.UUID
    service_id: uuid.UUID | None
    prompt: str
    source_storage_key: str | None
    reference_storage_keys: list[str]
    reference_takes: list[list[str]]
    elements: list[str]
    status: str
    storage_key: str | None
    error: str | None
    cost: Decimal
    attempts: int
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class NewGeneration:
    """A generation request to queue (references carry the elements to take from each)."""

    customer_id: uuid.UUID
    service_id: uuid.UUID | None
    prompt: str
    source_storage_key: str | None
    reference_storage_keys: list[str]
    reference_takes: list[list[str]]
    elements: list[str]


@dataclass(frozen=True, kw_only=True)
class GenerationQuota:
    """The customer's limits, checked at *now* under a row lock."""

    daily: int
    monthly: int
    now: datetime
