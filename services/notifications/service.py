"""Notification domain service."""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from services.logging import get_logger
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.events import DomainEvent

from .models import Notification
from .protocols import NotificationStore

if TYPE_CHECKING:
    from services.bookings.service import BookingService
    from services.customers.service import CustomerService
    from services.email.service import EmailService

log = get_logger(__name__)


class NotificationService:
    def __init__(
        self,
        store: NotificationStore,
        email_service: EmailService | None = None,
        bookings: BookingService | None = None,
        customers: CustomerService | None = None,
    ) -> None:
        self._store = store
        self._email_service = email_service
        self._bookings = bookings
        self._customers = customers

    def handle(self, event: DomainEvent) -> None:
        booking_id = uuid.UUID(event.data["booking_id"])
        org_id_raw = event.data.get("organization_id")
        org_id = uuid.UUID(org_id_raw) if org_id_raw else uuid.UUID(int=0)

        self._store.add(
            notification_id=uuid.uuid4(),
            organization_id=org_id,
            booking_id=booking_id,
            kind=event.name,
            occurred_at=event.occurred_at,
        )

        if self._email_service and self._bookings and self._customers:
            try:
                self._dispatch_email(event, str(booking_id))
            except Exception as exc:
                log.warning(
                    "notification.email_dispatch_failed",
                    error=str(exc),
                    booking_id=str(booking_id),
                )

    def _dispatch_email(self, event: DomainEvent, booking_id: str) -> None:
        from services.email.models import EmailTemplate

        template_map = {
            "booking.held": EmailTemplate.BOOKING_CONFIRMED,
            "booking.confirmed": EmailTemplate.BOOKING_CONFIRMED,
            "booking.rescheduled": EmailTemplate.BOOKING_RESCHEDULED,
            "booking.cancelled": EmailTemplate.BOOKING_CANCELLED,
        }
        template = template_map.get(event.name)
        if not template:
            return

        if not (self._email_service and self._bookings and self._customers):
            return

        booking = self._bookings.get(booking_id)
        customer = self._customers.get(booking.customer_id)
        if not customer.email:
            log.info("notification.skip_email_no_recipient", booking_id=booking_id)
            return

        booking_data = {
            "booking_id": booking.id,
            "customer_name": f"{customer.first_name} {customer.last_name}".strip() or "Customer",
            "service_name": booking.service_id,
            "personnel_name": booking.personnel_id,
            "date": booking.start.strftime("%Y-%m-%d"),
            "time": booking.start.strftime("%H:%M UTC"),
            "new_date": booking.start.strftime("%Y-%m-%d"),
            "new_time": booking.start.strftime("%H:%M UTC"),
        }

        self._email_service.send_booking_notification(
            to_email=customer.email,
            booking_data=booking_data,
            template=template,
        )

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Notification]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit
        )
        return Page(
            items=[
                Notification(
                    id=str(r["id"]),
                    booking_id=str(r["booking_id"]),
                    organization_id=str(r["organization_id"]) if r.get("organization_id") else None,
                    kind=r["kind"],
                    created_at=r["created_at"],
                )
                for r in items
            ],
            next_cursor=next_cursor,
            limit=limit,
        )
