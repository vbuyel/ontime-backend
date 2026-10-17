"""Booking events -> Google Calendar events (worker; idempotent).

Event ids are derived from ``(booking, calendar)``, so a redelivery is harmless: an
insert answering 409 becomes a patch, a delete answering 404/410 is success.
A.12: the admin's calendar shows the bookings of every master; a master's only their own.
A master with an e-mail is a guest of their bookings in the admin's calendar, so the bookings
also land in the master's own Google Calendar — unless the master connected that calendar
themselves (then it is synced directly, and a guest copy would be a duplicate).
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import uuid
from datetime import UTC
from typing import Any

from services.bookings.base import AbstractBookingService
from services.bookings.models import Booking
from services.catalog.base import AbstractCatalogService
from services.customers.base import AbstractCustomerService
from services.exceptions import DomainError
from services.personnel.base import AbstractPersonnelService
from services.shared.base_event_handler import EventHandlingService
from services.shared.events import DomainEvent

from .google_base import AbstractGoogleTokenKeeper
from .google_repository import AbstractGoogleTokenRepository
from .ports import GoogleCalendarApi, InvalidGrant
from .records import GoogleTokenRecord

SYNCED_EVENTS = ("booking.confirmed", "booking.rescheduled", "booking.cancelled", "booking.expired")
REMOVING_EVENTS = ("booking.cancelled", "booking.expired")


def event_id_for(booking_id: str, token_id: uuid.UUID) -> str:
    """Deterministic Google event id (base32hex alphabet ``a-v0-9``, 5..1024 chars)."""
    digest = hashlib.sha1(f"{booking_id}:{token_id}".encode()).digest()
    return base64.b32hexencode(digest).decode().lower().rstrip("=")


class GoogleCalendarSync(EventHandlingService):
    events = SYNCED_EVENTS

    def __init__(
        self,
        store: AbstractGoogleTokenRepository,
        api: GoogleCalendarApi,
        tokens: AbstractGoogleTokenKeeper,
        bookings: AbstractBookingService,
        labels: GoogleEventLabels,
    ) -> None:
        self._store = store
        self._api = api
        self._tokens = tokens
        self._bookings = bookings
        self._labels = labels

    def handle(self, event: DomainEvent) -> None:
        if event.name not in SYNCED_EVENTS:
            return
        booking = self._bookings.get(event.data["booking_id"])
        tokens = self._store.list_for_booking(
            uuid.UUID(booking.organization_id), uuid.UUID(booking.personnel_id)
        )
        own_calendar = any(t.personnel_id is not None for t in tokens)
        guest = None if own_calendar else self._labels.master_email(booking)
        for token in tokens:
            self._sync(token, booking, event.name, guest if token.personnel_id is None else None)

    def _sync(
        self, token: GoogleTokenRecord, booking: Booking, event_name: str, guest: str | None
    ) -> None:
        event_id = event_id_for(booking.id, token.id)
        # A revoked grant was already disconnected (and the user told) by the keeper.
        with contextlib.suppress(InvalidGrant):
            self._tokens.call(
                token, lambda access: self._apply(access, event_id, booking, event_name, guest)
            )

    def _apply(
        self, access: str, event_id: str, booking: Booking, event_name: str, guest: str | None
    ) -> None:
        notify = guest is not None
        if event_name in REMOVING_EVENTS:
            self._api.delete_event(access, event_id, notify)
            return
        if booking.status.value != "confirmed":
            return  # e.g. a stale "confirmed" event for a booking that was cancelled since
        body = self._labels.event_body(booking)
        if guest:
            body["attendees"] = [{"email": guest}]
        if event_name == "booking.rescheduled":
            if not self._api.patch_event(access, event_id, body, notify):
                self._api.insert_event(access, {"id": event_id, **body}, notify)
        elif not self._api.insert_event(access, {"id": event_id, **body}, notify):
            self._api.patch_event(access, event_id, body, notify)


class GoogleEventLabels:
    """Title and description of a booking's calendar event.

    Title: the service and the client's name. Description: the master and a link to the
    booking in OnTime (``/visits/<id>`` opens it for the admin and for its own master).
    The link is also the event's ``source``, which Google shows as a button.
    """

    def __init__(
        self,
        catalog: AbstractCatalogService,
        customers: AbstractCustomerService,
        personnel: AbstractPersonnelService,
        frontend_url: str,
    ) -> None:
        self._catalog = catalog
        self._customers = customers
        self._personnel = personnel
        self._frontend_url = frontend_url.rstrip("/")

    def booking_url(self, booking: Booking) -> str:
        return f"{self._frontend_url}/visits/{booking.id}"

    def event_body(self, booking: Booking) -> dict[str, Any]:
        service, master, who = self._names(booking)
        link = self.booking_url(booking)
        lines = [f"Мастер: {master}" if master else "", f"Запись в OnTime: {link}"]
        return {
            "summary": f"{service} — {who}".strip(" —"),
            "description": "\n".join(line for line in lines if line),
            "source": {"title": "Открыть в OnTime", "url": link},
            "start": {"dateTime": booking.start.astimezone(UTC).isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": booking.end.astimezone(UTC).isoformat(), "timeZone": "UTC"},
        }

    def master_email(self, booking: Booking) -> str | None:
        try:
            return self._personnel.get(booking.personnel_id, include_deleted=True).email
        except DomainError:
            return None

    def _names(self, booking: Booking) -> tuple[str, str, str]:
        try:
            service = self._catalog.get(booking.service_id, include_deleted=True).name
            master = self._personnel.get(booking.personnel_id, include_deleted=True).name
            customer = self._customers.get(booking.customer_id)
        except DomainError:
            return "Booking", "", ""
        return service, master, f"{customer.first_name} {customer.last_name}".strip()
