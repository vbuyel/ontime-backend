"""Payment storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from typing import Any

from services.payments.records import (
    BookingPaymentRecord,
    OrganizationStripeRecord,
    PaymentCustomerRecord,
    TransactionRecord,
    WebhookEventRecord,
)
from services.shared.base_repository import BaseRepository


class AbstractPaymentRepository(BaseRepository):
    """Payment storage. Implemented by ``database.repositories.payments.SqlPaymentRepository``."""

    @abstractmethod
    def get_booking(self, booking_id: uuid.UUID) -> BookingPaymentRecord | None:
        ...

    @abstractmethod
    def update_booking_payment(
        self,
        booking_id: uuid.UUID,
        *,
        payment_status: str | None = None,
        payment_method_id: str | None = None,
        expected_from: set[str] | None = None,
    ) -> bool:
        """Compare-and-set on ``payment_status``; ``False`` when the guard did not match."""

    @abstractmethod
    def get_customer(self, customer_id: uuid.UUID) -> PaymentCustomerRecord | None:
        ...

    @abstractmethod
    def set_customer_stripe_id(self, customer_id: uuid.UUID, stripe_id: str) -> str:
        """First writer wins; returns the id that is stored afterwards."""

    @abstractmethod
    def get_organization_stripe(
        self, organization_id: uuid.UUID
    ) -> OrganizationStripeRecord | None: ...

    @abstractmethod
    def upsert_transaction(self, **fields: Any) -> TransactionRecord:
        """Insert by ``idempotency_key``; an existing row is returned untouched."""

    @abstractmethod
    def update_transaction(
        self, idempotency_key: str, **fields: Any
    ) -> TransactionRecord | None: ...

    @abstractmethod
    def get_transaction(self, idempotency_key: str) -> TransactionRecord | None: ...

    @abstractmethod
    def get_transaction_by_intent(self, intent_id: str) -> TransactionRecord | None: ...

    @abstractmethod
    def record_event(self, event_id: str, event_type: str, payload: dict[str, Any]) -> bool:
        """Store the event and queue its processing in ONE transaction."""

    @abstractmethod
    def get_event(self, event_id: str) -> WebhookEventRecord | None: ...

    @abstractmethod
    def mark_event_processed(self, event_id: str) -> None: ...
