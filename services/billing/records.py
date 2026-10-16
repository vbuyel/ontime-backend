"""Values returned by the billing repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class SubscriptionRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    stripe_customer_id: str | None
    stripe_subscription_id: str | None
    status: str
    tier: str
    included_personnel: int
    trial_end: datetime | None
    current_period_end: datetime | None
    past_due_since: datetime | None
    plan_personnel: int | None
    plan_services: int | None
    plan_changed_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class InvoiceRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    stripe_invoice_id: str
    billing_period: str
    base_amount: Decimal
    penalty_percentage: int
    penalty_amount: Decimal
    total_amount: Decimal
    currency: str
    status: str
    due_date: datetime | None
    paid_at: datetime | None
    hosted_invoice_url: str | None


@dataclass(frozen=True, kw_only=True)
class BillingOrganizationRecord(BaseRecord):
    id: uuid.UUID
    name: str
    stripe_account_id: str | None
    charges_enabled: bool
    payouts_enabled: bool
