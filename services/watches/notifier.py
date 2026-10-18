"""Tell clients that the time they wanted is free (e-mail and Telegram).

Runs in the worker: right after a booking is cancelled, expired or moved (the usual way a
slot frees up), and as a periodic sweep (working hours, days off and calendars change too).
Idempotent: the message dedupe key is the watch, and a watch is finished once.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from core.config import settings
from services.availability.models import Slot
from services.catalog.base import AbstractCatalogService
from services.customers.base import AbstractCustomerService
from services.email.models import EmailTemplate
from services.exceptions import DomainError
from services.logging import get_logger
from services.messaging.ports import Button, Keyboard
from services.notifications.base import AbstractContactBook, AbstractCourier
from services.notifications.messages import Delivery
from services.organizations.base import AbstractOrganizationService
from services.personnel.base import AbstractPersonnelService
from services.shared.events import DomainEvent

from .base import AbstractWatchNotifier
from .finder import WindowFinder
from .models import WatchStatus
from .records import SlotWatchRecord
from .repository import AbstractWatchRepository

log = get_logger(__name__)

KIND = "watch.slot_free"
EVENTS = ("booking.cancelled", "booking.expired", "booking.rescheduled")
BATCH = 500
SUBJECT = "Освободилось нужное вам время"
CALL_TO_BOOK = "Успейте записаться, пока окно не заняли:"


class WatchLookups:
    """The services that name things in the message (one argument instead of four)."""

    def __init__(
        self,
        catalog: AbstractCatalogService,
        personnel: AbstractPersonnelService,
        organizations: AbstractOrganizationService,
        customers: AbstractCustomerService,
    ) -> None:
        self.catalog = catalog
        self.personnel = personnel
        self.organizations = organizations
        self.customers = customers


class SlotWatchNotifier(AbstractWatchNotifier):
    events = EVENTS

    def __init__(
        self,
        store: AbstractWatchRepository,
        finder: WindowFinder,
        lookups: WatchLookups,
        contacts: AbstractContactBook,
        courier: AbstractCourier,
    ) -> None:
        self._store = store
        self._finder = finder
        self._lookups = lookups
        self._contacts = contacts
        self._courier = courier

    def handle(self, event: DomainEvent) -> None:
        raw = event.data.get("organization_id")
        self.check(uuid.UUID(raw) if raw else None)

    def check(self, organization_id: uuid.UUID | None = None, now: datetime | None = None) -> int:
        self._store.expire_past(now or datetime.now(UTC))
        notified = sum(self._check_one(w) for w in self._store.active(organization_id, BATCH))
        if notified:
            log.info("watch.notified", count=notified)
        return notified

    def _check_one(self, watch: SlotWatchRecord) -> int:
        personnel = str(watch.personnel_id) if watch.personnel_id else None
        try:
            free = self._finder.free(
                str(watch.service_id), personnel, watch.window_start, watch.window_end
            )
        except DomainError:  # the service or master was retired: nothing left to wait for
            self._store.finish(watch.id, WatchStatus.EXPIRED.value)
            return 0
        if not free:
            return 0
        self._tell(watch, free[0])
        return int(self._store.finish(watch.id, WatchStatus.NOTIFIED.value))

    def _tell(self, watch: SlotWatchRecord, slot: Slot) -> None:
        customer = self._lookups.customers.get(str(watch.customer_id))
        contact = self._contacts.customer(customer.id)
        summary, link = self._summary(watch, slot), _booking_link(watch, slot)
        # body = f"{summary}\n{CALL_TO_BOOK}\n{link}"
        body = f"{summary}\n{CALL_TO_BOOK}"
        email = self._delivery(watch, "email").email(
            customer.email or "", EmailTemplate.NOTICE, {"subject": SUBJECT, "message": body}
        )
        self._courier.email(contact, email)
        buttons = _buttons(link)
        # In Telegram the "Записаться" button carries the link; the text names the visit only.
        text = summary if buttons else body
        self._courier.telegram(contact, self._delivery(watch, "telegram"), text, buttons)

    @staticmethod
    def _delivery(watch: SlotWatchRecord, channel: str) -> Delivery:
        return Delivery(
            kind=KIND,
            organization_id=watch.organization_id,
            dedupe_key=f"watch:{watch.id}:{channel}",
        )

    def _summary(self, watch: SlotWatchRecord, slot: Slot) -> str:
        lookups = self._lookups
        service = lookups.catalog.get(str(watch.service_id), include_deleted=True).name
        master = lookups.personnel.get(slot.personnel_id, include_deleted=True).name
        tz = ZoneInfo(lookups.organizations.get(str(watch.organization_id)).timezone)
        return f"{SUBJECT}\n{service} — {master}\n{slot.start.astimezone(tz):%Y-%m-%d %H:%M}"


def _booking_link(watch: SlotWatchRecord, slot: Slot) -> str:
    query = urlencode(
        {
            "org": str(watch.organization_id),
            "service": str(watch.service_id),
            "personnel": slot.personnel_id,
        }
    )
    return f"{settings.frontend_url.rstrip('/')}/book?{query}"


def _buttons(link: str) -> Keyboard:
    """Telegram refuses a url button that points at localhost or plain http."""
    if not link.startswith("https://"):
        return ()
    return [[Button("Записаться", url=link)]]
