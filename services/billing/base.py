"""Abstract classes of the billing domain (implementations live next to them)."""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from decimal import Decimal
from typing import Any

from services.billing.records import InvoiceRecord, SubscriptionRecord
from services.shared.base_event_handler import EventHandlingService
from services.shared.base_service import BaseService


class AbstractBillingService(BaseService):
    """What the business admin sees and does about its own subscription."""

    @abstractmethod
    def subscription_status(
        self, organization_id: str, now: datetime | None = None
    ) -> dict[str, Any]: ...

    @abstractmethod
    def list_invoices(self, organization_id: str) -> list[InvoiceRecord]: ...

    @abstractmethod
    def pay_invoice(self, organization_id: str, invoice_id: str) -> InvoiceRecord: ...

    @abstractmethod
    def add_payment_method_session(self, organization_id: str) -> str:
        """A Stripe Checkout (setup mode) URL: card data never touches this backend."""

    @abstractmethod
    def change_plan(
        self, organization_id: str, personnel: int, services: int, now: datetime | None = None
    ) -> dict[str, Any]:
        """Fix how many masters and services the organization pays for; once a month."""


class AbstractConnectService(BaseService):
    """Stripe Connect onboarding of a business (it receives prepaid visits)."""

    @abstractmethod
    def onboarding_link(self, organization_id: str, admin_email: str | None) -> str: ...

    @abstractmethod
    def connect_status(self, organization_id: str) -> dict[str, bool]: ...


class AbstractSubscriptionProvisioner(EventHandlingService):
    @abstractmethod
    def provision(
        self, organization_id: uuid.UUID, email: str, name: str
    ) -> SubscriptionRecord:
        """Create the subscription (trial) of a new business. Idempotent."""


class AbstractOverdueProcessor(BaseService):
    @abstractmethod
    def process_overdue(self, now: datetime | None = None) -> int:
        """Apply penalties, send warnings, delete at the threshold. Idempotent per day."""


class AbstractStripePlan(ABC):
    """The organization's price: a base fee plus one per master and per service of its plan."""

    @abstractmethod
    def ready(self) -> bool:
        """Stripe and every price id are configured."""

    @abstractmethod
    def quote(self, organization_id: uuid.UUID) -> dict[str, Decimal | int | str]: ...

    @abstractmethod
    def items(self, organization_id: uuid.UUID) -> list[dict[str, Any]]:
        """Subscription line items; a zero count omits that price."""


class AbstractAdminNotifier(ABC):
    @abstractmethod
    def notify_admins(
        self, organization_id: uuid.UUID, subject: str, message: str, dedupe: str
    ) -> None: ...

    @abstractmethod
    def notify(
        self, email: str, subject: str, message: str, dedupe: str, organization_id: uuid.UUID
    ) -> None: ...
