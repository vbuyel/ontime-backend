"""Values returned by the payment repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class BookingPaymentRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    customer_id: uuid.UUID
    status: str
    starts_at: datetime
    price_currency: str
    payment_type: str
    service_amount: Decimal
    platform_fee_amount: Decimal
    total_amount: Decimal
    payment_status: str
    stripe_payment_method_id: str | None
    remember_card: bool


@dataclass(frozen=True, kw_only=True)
class PaymentCustomerRecord(BaseRecord):
    id: uuid.UUID
    name: str
    email: str | None
    stripe_customer_id: str | None


@dataclass(frozen=True, kw_only=True)
class OrganizationStripeRecord(BaseRecord):
    stripe_account_id: str | None
    charges_enabled: bool
    payouts_enabled: bool


@dataclass(frozen=True, kw_only=True)
class TransactionRecord(BaseRecord):
    id: uuid.UUID
    booking_id: uuid.UUID
    customer_id: uuid.UUID
    organization_id: uuid.UUID
    amount: Decimal
    currency: str
    status: str
    kind: str
    idempotency_key: str
    provider_reference: str | None
    stripe_payment_intent_id: str | None
    platform_fee_amount: Decimal


@dataclass(frozen=True, kw_only=True)
class WebhookEventRecord(BaseRecord):
    id: str
    type: str
    payload: dict[str, Any]
    processed_at: datetime | None
