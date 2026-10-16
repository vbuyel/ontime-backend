"""Billing storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime
from typing import Any

from services.billing.records import BillingOrganizationRecord, InvoiceRecord, SubscriptionRecord
from services.shared.base_repository import BaseRepository


class AbstractBillingRepository(BaseRepository):
    """Billing storage. Implemented by ``database.repositories.billing.SqlBillingRepository``."""

    @abstractmethod
    def get_subscription(self, organization_id: uuid.UUID) -> SubscriptionRecord | None:
        ...

    @abstractmethod
    def find_subscription(
        self, *, stripe_subscription_id: str | None = None, stripe_customer_id: str | None = None
    ) -> SubscriptionRecord | None:
        ...

    @abstractmethod
    def create_subscription(self, **fields: Any) -> SubscriptionRecord:
        """Idempotent per organization (``UNIQUE(organization_id)``)."""

    @abstractmethod
    def update_subscription(
        self, organization_id: uuid.UUID, **fields: Any
    ) -> SubscriptionRecord | None: ...

    @abstractmethod
    def replace_plan(
        self,
        organization_id: uuid.UUID,
        *,
        seen_changed_at: datetime | None,
        seen_personnel: int | None,
        personnel: int | None,
        services: int | None,
        changed_at: datetime | None,
    ) -> SubscriptionRecord | None:
        """Write the plan only if it is still the one that was read; ``None`` otherwise."""

    @abstractmethod
    def list_past_due(self) -> list[SubscriptionRecord]: ...

    @abstractmethod
    def count_personnel(self, organization_id: uuid.UUID) -> int: ...

    @abstractmethod
    def count_services(self, organization_id: uuid.UUID) -> int:
        """Live catalogue services; a retired one frees its place in the plan."""

    @abstractmethod
    def upsert_invoice(self, **fields: Any) -> InvoiceRecord: ...

    @abstractmethod
    def update_invoice(self, invoice_id: uuid.UUID, **fields: Any) -> None: ...

    @abstractmethod
    def list_invoices(
        self, organization_id: uuid.UUID, limit: int = 100
    ) -> list[InvoiceRecord]: ...

    @abstractmethod
    def get_invoice(
        self, organization_id: uuid.UUID, invoice_id: uuid.UUID
    ) -> InvoiceRecord | None: ...

    @abstractmethod
    def latest_open_invoice(self, organization_id: uuid.UUID) -> InvoiceRecord | None: ...

    @abstractmethod
    def get_organization(self, organization_id: uuid.UUID) -> BillingOrganizationRecord | None: ...

    @abstractmethod
    def set_stripe_account(self, organization_id: uuid.UUID, account_id: str) -> str:
        """First writer wins; returns the stored account id."""

    @abstractmethod
    def update_connect_status(self, account_id: str, *, charges: bool, payouts: bool) -> bool: ...

    @abstractmethod
    def admin_emails(self, organization_id: uuid.UUID) -> list[str]: ...
