"""Payments storage: transactions, booking payment state, Stripe webhook intake."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.booking import BookingRow
from database.models.customer import CustomerRow
from database.models.features import StripeEventRow
from database.models.misc import PaymentTransactionRow
from database.models.organization import OrganizationRow
from services.payments.records import (
    BookingPaymentRecord,
    OrganizationStripeRecord,
    PaymentCustomerRecord,
    TransactionRecord,
    WebhookEventRecord,
)
from services.payments.repository import AbstractPaymentRepository

from .base import BaseSqlRepository, to_record
from .outbox import outbox_event


def _tx_record(row: PaymentTransactionRow) -> TransactionRecord:
    return to_record(TransactionRecord, row)


def booking_payment_record(r: BookingRow) -> BookingPaymentRecord:
    return to_record(BookingPaymentRecord, r)


class SqlPaymentRepository(BaseSqlRepository, AbstractPaymentRepository):
    # --- bookings -----------------------------------------------------------
    def get_booking(self, booking_id: uuid.UUID) -> BookingPaymentRecord | None:
        with self._session() as s:
            row = s.get(BookingRow, booking_id)
            return booking_payment_record(row) if row else None

    def update_booking_payment(
        self,
        booking_id: uuid.UUID,
        *,
        payment_status: str | None = None,
        payment_method_id: str | None = None,
        expected_from: set[str] | None = None,
    ) -> bool:
        """Compare-and-set on ``payment_status``; ``False`` when the guard did not match."""
        given = {"payment_status": payment_status, "stripe_payment_method_id": payment_method_id}
        values = {column: value for column, value in given.items() if value is not None}
        if not values:
            return True
        stmt = update(BookingRow).where(BookingRow.id == booking_id)
        if expected_from is not None:
            stmt = stmt.where(BookingRow.payment_status.in_(expected_from))
        with self._transaction() as s:
            result = s.execute(stmt.values(**values))
            return (result.rowcount or 0) > 0  # type: ignore[attr-defined]

    # --- customers / organizations -----------------------------------------
    def get_customer(self, customer_id: uuid.UUID) -> PaymentCustomerRecord | None:
        with self._session() as s:
            row = s.get(CustomerRow, customer_id)
            if row is None:
                return None
            return PaymentCustomerRecord(
                id=row.id,
                name=f"{row.first_name} {row.last_name}".strip(),
                email=row.email,
                stripe_customer_id=row.stripe_customer_id,
            )

    def set_customer_stripe_id(self, customer_id: uuid.UUID, stripe_id: str) -> str:
        """First writer wins; returns the id that is stored afterwards."""
        with self._transaction() as s:
            row = s.get(CustomerRow, customer_id, with_for_update=True)
            if row is None:
                return stripe_id
            if row.stripe_customer_id is None:
                row.stripe_customer_id = stripe_id
            return row.stripe_customer_id

    def get_organization_stripe(
        self, organization_id: uuid.UUID
    ) -> OrganizationStripeRecord | None:
        with self._session() as s:
            row = s.get(OrganizationRow, organization_id)
            if row is None:
                return None
            return OrganizationStripeRecord(
                stripe_account_id=row.stripe_account_id,
                charges_enabled=row.stripe_charges_enabled,
                payouts_enabled=row.stripe_payouts_enabled,
            )

    # --- transactions --------------------------------------------------------
    def upsert_transaction(self, **fields: Any) -> TransactionRecord:
        """Insert by ``idempotency_key``; an existing row is returned untouched."""
        key = fields["idempotency_key"]
        fields.setdefault("id", uuid.uuid4())
        with self._transaction() as s:
            s.execute(
                pg_insert(PaymentTransactionRow)
                .values(**fields)
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
            )
            row = s.execute(
                select(PaymentTransactionRow).where(PaymentTransactionRow.idempotency_key == key)
            ).scalar_one()
            return _tx_record(row)

    def update_transaction(self, idempotency_key: str, **fields: Any) -> TransactionRecord | None:
        with self._transaction() as s:
            row = s.execute(
                select(PaymentTransactionRow)
                .where(PaymentTransactionRow.idempotency_key == idempotency_key)
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                return None
            for k, v in fields.items():
                setattr(row, k, v)
            s.flush()
            return _tx_record(row)

    def get_transaction(self, idempotency_key: str) -> TransactionRecord | None:
        with self._session() as s:
            row = s.execute(
                select(PaymentTransactionRow).where(
                    PaymentTransactionRow.idempotency_key == idempotency_key
                )
            ).scalar_one_or_none()
            return _tx_record(row) if row else None

    def get_transaction_by_intent(self, intent_id: str) -> TransactionRecord | None:
        with self._session() as s:
            row = s.execute(
                select(PaymentTransactionRow)
                .where(
                    PaymentTransactionRow.stripe_payment_intent_id == intent_id,
                    PaymentTransactionRow.kind != "refund",
                )
                .limit(1)
            ).scalar_one_or_none()
            return _tx_record(row) if row else None

    # --- webhook intake ------------------------------------------------------
    def record_event(self, event_id: str, event_type: str, payload: dict[str, Any]) -> bool:
        """Store the event and queue its processing in ONE transaction.

        ``False`` for a duplicate delivery (the Stripe event id is the primary key).
        """
        with self._transaction() as s:
            inserted = s.execute(
                pg_insert(StripeEventRow)
                .values(id=event_id, type=event_type, payload=payload)
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(StripeEventRow.id)
            ).first()
            if inserted is None:
                return False
            s.add(
                outbox_event(
                    aggregate_type="stripe_event",
                    aggregate_id=None,
                    organization_id=None,
                    event_type="stripe.event",
                    payload={"stripe_event_id": event_id},
                )
            )
            return True

    def get_event(self, event_id: str) -> WebhookEventRecord | None:
        with self._session() as s:
            row = s.get(StripeEventRow, event_id)
            if row is None:
                return None
            return to_record(WebhookEventRecord, row)

    def mark_event_processed(self, event_id: str) -> None:
        with self._transaction() as s:
            s.execute(
                update(StripeEventRow)
                .where(StripeEventRow.id == event_id)
                .values(processed_at=func.now())
            )
