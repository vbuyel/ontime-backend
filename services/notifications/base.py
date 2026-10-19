"""Abstract classes of the notification domain (implementations live next to them)."""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from typing import TYPE_CHECKING

from services.notifications.models import Notification
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.base_service import BaseService
from services.shared.retry import BatchResult

if TYPE_CHECKING:
    from services.bookings.models import Booking
    from services.customers.models import Customer
    from services.messaging.ports import Keyboard
    from services.messaging.records import ContactRecord

    from .messages import Delivery, Notice, OutgoingEmail, OutgoingTelegram
    from .records import QueuedMessageRecord


class AbstractNotificationService(BaseService):
    """Read side: the notification log shown to the organization."""

    @abstractmethod
    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Notification]: ...


class AbstractMessageQueue(BaseService):
    """Queues messages as rows; the worker sends them. Cheap: safe inside a request.

    Every method returns ``False`` when the ``dedupe_key`` was already queued.
    """

    @abstractmethod
    def email(self, message: OutgoingEmail) -> bool: ...

    @abstractmethod
    def telegram(self, message: OutgoingTelegram) -> bool: ...

    @abstractmethod
    def record(self, kind: str, organization_id: uuid.UUID | None, booking_id: uuid.UUID,
               dedupe_key: str | None) -> bool:
        """An ``internal`` row: the event happened (shown in the notification log)."""

    @abstractmethod
    def notice(self, notice: Notice) -> bool: ...

    @abstractmethod
    def password_reset(self, to_email: str, reset_link: str, expiry_minutes: int) -> None: ...

    @abstractmethod
    def email_change(self, to_email: str, confirm_link: str, expiry_hours: int) -> None: ...

    @abstractmethod
    def invitation(self, to_email: str, accept_link: str, expiry_hours: int,
                   organization_id: uuid.UUID | None = None) -> None: ...


class NotificationChannel(ABC):
    """Sends one queued message over one transport; raises to signal a failure."""

    #: The ``notifications.channel`` value this channel delivers.
    name: str

    @abstractmethod
    def send(self, row: QueuedMessageRecord) -> None: ...


class AbstractNotificationDispatcher(BaseService):
    @abstractmethod
    def deliver_pending(self) -> BatchResult:
        """Send one batch from each channel's queue (retry bookkeeping is in the store)."""


class AbstractReminderScheduler(BaseService):
    @abstractmethod
    def queue_reminders(self, now: datetime | None = None) -> int:
        """Queue due reminders for confirmed bookings; returns how many were new."""


class AbstractVisitWatch(BaseService):
    @abstractmethod
    def flag_unconfirmed(self, now: datetime | None = None) -> int:
        """Alert staff to visits soon whose client ignored the reminder; returns how many."""


class AbstractContactBook(ABC):
    """Who can be reached on which channel."""

    @abstractmethod
    def customer(self, customer_id: str) -> ContactRecord: ...

    @abstractmethod
    def staff(self, organization_id: uuid.UUID, personnel_id: str) -> list[ContactRecord]: ...


class AbstractBookingContext(ABC):
    """Template variables describing a booking (names, local date and time)."""

    @abstractmethod
    def build(self, booking: Booking, customer: Customer) -> dict[str, str]: ...


class AbstractCourier(ABC):
    """Queues a message on a channel only when the recipient can and wants to receive it."""

    @abstractmethod
    def email(self, contact: ContactRecord, message: OutgoingEmail) -> bool: ...

    @abstractmethod
    def telegram(
        self, contact: ContactRecord, delivery: Delivery, text: str, buttons: Keyboard = ()
    ) -> bool: ...
