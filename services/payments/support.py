"""Small collaborators shared by the card, charge and refund services."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from services.exceptions import ValidationError
from services.notifications.base import AbstractMessageQueue
from services.notifications.messages import Notice

from .base import AbstractCustomerNotices, AbstractStripeCustomers
from .money import to_minor
from .ports import PaymentGateway
from .records import BookingPaymentRecord, OrganizationStripeRecord
from .repository import AbstractPaymentRepository


def require_booking(store: AbstractPaymentRepository, booking_id: str) -> BookingPaymentRecord:
    try:
        booking = store.get_booking(uuid.UUID(booking_id))
    except ValueError:
        booking = None
    if booking is None:
        raise ValidationError("Booking not found")
    return booking


class StripeCustomers(AbstractStripeCustomers):
    def __init__(self, store: AbstractPaymentRepository, gateway: PaymentGateway) -> None:
        self._store = store
        self._gateway = gateway

    def ensure(self, customer_id: uuid.UUID) -> str:
        customer = self._store.get_customer(customer_id)
        if customer is None:
            raise ValidationError("Customer not found")
        if customer.stripe_customer_id:
            return customer.stripe_customer_id
        created = self._gateway.create_customer(
            email=customer.email,
            name=customer.name,
            metadata={"customer_id": str(customer_id)},
            idempotency_key=f"customer:{customer_id}",
        )
        return self._store.set_customer_stripe_id(customer_id, created)


class CustomerNotices(AbstractCustomerNotices):
    def __init__(self, store: AbstractPaymentRepository, queue: AbstractMessageQueue) -> None:
        self._store = store
        self._queue = queue

    def send(self, booking: BookingPaymentRecord, subject: str, message: str, dedupe: str) -> None:
        customer = self._store.get_customer(booking.customer_id)
        if not customer or not customer.email:
            return
        self._queue.notice(
            Notice(
                to_email=customer.email,
                subject=subject,
                message=message,
                organization_id=booking.organization_id,
                booking_id=booking.id,
                dedupe_key=dedupe,
            )
        )


@dataclass(frozen=True)
class ChargeSpec:
    """What the one charge of a booking collects and where the money goes."""

    prepaid: bool
    amount: Decimal
    kind: str
    key: str
    application_fee_minor: int | None
    destination: str | None
    paid_status: str

    @property
    def in_flight_status(self) -> str:
        return "pending" if self.prepaid else "fee_pending"

    @classmethod
    def prepaid_visit(cls, booking: BookingPaymentRecord, account: str) -> ChargeSpec:
        """Service plus fee as a destination charge; the fee stays with the platform."""
        return cls(
            prepaid=True,
            amount=booking.total_amount,
            kind="full_payment",
            key=f"pay:{booking.id}",
            application_fee_minor=to_minor(booking.platform_fee_amount),
            destination=account,
            paid_status="paid",
        )

    @classmethod
    def platform_fee(cls, booking: BookingPaymentRecord) -> ChargeSpec:
        """``on_site``: only the platform fee is charged online."""
        return cls(
            prepaid=False,
            amount=booking.total_amount,
            kind="platform_fee",
            key=f"fee:{booking.id}",
            application_fee_minor=None,
            destination=None,
            paid_status="fee_paid",
        )


def accepts_online_payments(org: OrganizationStripeRecord | None) -> bool:
    return bool(org and org.charges_enabled and org.stripe_account_id)
