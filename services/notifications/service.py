"""Notification domain service.

Nothing here talks to SMTP or Telegram inside a request, or inside the event handler.
Messages are *queued* as rows in ``notifications`` (``channel='email'`` or
``'telegram'``, status ``queued``) and sent by the worker (`deliver_pending`) with
retries and a dead-letter state, so a slow or dead provider never affects the API and
one channel failing never affects the other.

A booking event reaches up to three kinds of recipient — the client, the master and the
organization's admins — each on both channels they have opted into. E-mail is always
available; Telegram only once the user has linked a chat.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from core.config import settings
from services.email.models import EmailTemplate
from services.exceptions import DomainError
from services.logging import get_logger
from services.messaging.telegram import TelegramSendError
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.events import DomainEvent
from services.shared.retry import BatchResult, PermanentDeliveryError, exponential_backoff

from . import text
from .models import Notification
from .protocols import NotificationStore

if TYPE_CHECKING:
    from services.bookings.models import Booking
    from services.bookings.service import BookingService
    from services.catalog.service import CatalogService
    from services.customers.service import CustomerService
    from services.email.service import EmailService
    from services.messaging.telegram import TelegramApi
    from services.organizations.service import OrganizationService
    from services.personnel.service import PersonnelService

log = get_logger(__name__)

# Reminders go out this long before the start (label -> lead time). Decision A.6: 24h only.
# Add e.g. ("2h", timedelta(hours=2)) to send a second one.
REMINDER_LEADS: tuple[tuple[str, timedelta], ...] = (("24h", timedelta(hours=24)),)
# A reminder is sent once the start is within `lead`, but only while that moment is
# recent: a booking made 3 hours before it starts never gets a "24h" reminder. This
# window is also how long the worker may be down without losing reminders.
REMINDER_CATCH_UP = timedelta(minutes=30)

_EVENT_TEMPLATES: dict[str, EmailTemplate] = {
    "booking.held": EmailTemplate.BOOKING_HELD,
    "booking.confirmed": EmailTemplate.BOOKING_CONFIRMED,
    "booking.rescheduled": EmailTemplate.BOOKING_RESCHEDULED,
    "booking.cancelled": EmailTemplate.BOOKING_CANCELLED,
}


class EmailDeliveryError(Exception):
    """The mail transport refused or could not deliver a message."""


class NotificationService:
    def __init__(
        self,
        store: NotificationStore,
        email_service: EmailService | None = None,
        bookings: BookingService | None = None,
        customers: CustomerService | None = None,
        catalog: CatalogService | None = None,
        personnel: PersonnelService | None = None,
        organizations: OrganizationService | None = None,
        *,
        batch_size: int | None = None,
        max_attempts: int | None = None,
        messaging: Any = None,
        telegram: TelegramApi | None = None,
    ) -> None:
        self._store = store
        self._messaging = messaging  # SqlMessagingRepository: contacts + preferences
        self._telegram = telegram
        self._email_service = email_service
        self._bookings = bookings
        self._customers = customers
        self._catalog = catalog
        self._personnel = personnel
        self._organizations = organizations
        self._batch_size = batch_size or settings.email_batch_size
        self._max_attempts = max_attempts or settings.email_max_attempts

    # ------------------------------------------------------------------
    # Event handler (called by the outbox relay; idempotent per event.id)
    # ------------------------------------------------------------------
    def handle(self, event: DomainEvent) -> None:
        if event.name == "user.registered":
            self._handle_user_registered(event)
            return

        booking_id = uuid.UUID(event.data["booking_id"])
        org_id_raw = event.data.get("organization_id")
        org_id = uuid.UUID(org_id_raw) if org_id_raw else None

        self._store.add(
            uuid.uuid4(),
            org_id,
            booking_id,
            event.name,
            channel="internal",
            status="sent",
            dedupe_key=self._dedupe(event, "internal"),
        )
        self._fan_out(event, booking_id, org_id)

    @staticmethod
    def _dedupe(event: DomainEvent, suffix: str) -> str | None:
        return f"{event.id}:{suffix}" if event.id else None

    def _handle_user_registered(self, event: DomainEvent) -> None:
        org_id_raw = event.data.get("organization_id")
        self.queue_email(
            kind=event.name,
            to_email=event.data["email"],
            template=EmailTemplate.WELCOME,
            context={"user_name": event.data.get("name", "")},
            organization_id=uuid.UUID(org_id_raw) if org_id_raw else None,
            dedupe_key=self._dedupe(event, "email"),
        )

    # ------------------------------------------------------------------
    # Fan-out: client + master + admins, e-mail + Telegram
    # ------------------------------------------------------------------
    def _fan_out(
        self, event: DomainEvent, booking_id: uuid.UUID, org_id: uuid.UUID | None
    ) -> None:
        template = _EVENT_TEMPLATES.get(event.name)
        if template is None or not (self._bookings and self._customers):
            return
        try:
            booking = self._bookings.get(str(booking_id))
            customer = self._customers.get(booking.customer_id)
        except DomainError as exc:
            # Permanent: the booking / client is gone — retrying cannot help.
            log.info("notification.skip_fanout", booking_id=str(booking_id), reason=str(exc))
            return
        context = self._booking_context(booking, customer)
        contact = self._customer_contact(customer.id)

        # The client. The e-mail dedupe key keeps its historical shape.
        if customer.email and contact["email_enabled"]:
            self.queue_email(
                kind=event.name,
                to_email=customer.email,
                template=template,
                context=context,
                organization_id=org_id,
                booking_id=booking_id,
                dedupe_key=self._dedupe(event, "email"),
            )
        elif not customer.email:
            log.info("notification.skip_email_no_recipient", booking_id=str(booking_id))
        self._queue_telegram_for(
            contact,
            kind=event.name,
            message=text.customer_text(event.name, context),
            organization_id=org_id,
            booking_id=booking_id,
            dedupe_key=self._dedupe(event, f"telegram:{contact['user_id']}"),
        )

        # The master and the admins (a solo owner is both: one entry per user).
        if self._messaging is None or org_id is None:
            return
        subject, body = text.staff_message(event.name, context)
        for staff in self._messaging.staff_contacts(org_id, uuid.UUID(booking.personnel_id)):
            if staff["user_id"] == contact["user_id"]:
                continue  # never notify the client twice
            if staff["email_enabled"] and staff["email"]:
                self.queue_email(
                    kind=event.name,
                    to_email=staff["email"],
                    template=EmailTemplate.NOTICE,
                    context={"subject": subject, "message": body},
                    organization_id=org_id,
                    booking_id=booking_id,
                    dedupe_key=self._dedupe(event, f"email:{staff['user_id']}"),
                )
            self._queue_telegram_for(
                staff,
                kind=event.name,
                message=body,
                organization_id=org_id,
                booking_id=booking_id,
                dedupe_key=self._dedupe(event, f"telegram:{staff['user_id']}"),
            )

    def _queue_telegram_for(
        self,
        contact: dict[str, Any],
        *,
        kind: str,
        message: str,
        organization_id: uuid.UUID | None,
        booking_id: uuid.UUID | None,
        dedupe_key: str | None,
    ) -> bool:
        """Queue a Telegram message when the user linked a chat and wants them.

        Linking is the opt-in: no binding means no message, whatever the preference says.
        """
        if self._telegram is None or not contact["chat_id"] or not contact["telegram_enabled"]:
            return False
        return self.queue_telegram(
            kind=kind,
            chat_id=contact["chat_id"],
            message=message,
            organization_id=organization_id,
            booking_id=booking_id,
            dedupe_key=dedupe_key,
        )

    def _customer_contact(self, customer_id: str) -> dict[str, Any]:
        """Channels of the account behind a client profile; a walk-in client has none."""
        default: dict[str, Any] = {
            "user_id": None,
            "chat_id": None,
            "email_enabled": True,
            "telegram_enabled": False,
        }
        if self._messaging is None:
            return default
        try:
            return self._messaging.customer_contact(uuid.UUID(customer_id))
        except ValueError:
            return default

    # ------------------------------------------------------------------
    # Queueing (cheap INSERTs — safe to call from a request)
    # ------------------------------------------------------------------
    def queue_email(
        self,
        *,
        kind: str,
        to_email: str,
        template: EmailTemplate,
        context: dict[str, Any],
        organization_id: uuid.UUID | None = None,
        booking_id: uuid.UUID | None = None,
        dedupe_key: str | None = None,
    ) -> bool:
        """Put an e-mail in the queue. ``False`` if ``dedupe_key`` was already queued."""
        created = self._store.add(
            uuid.uuid4(),
            organization_id,
            booking_id,
            kind,
            channel="email",
            status="queued",
            recipient=to_email,
            template=template.value,
            payload=context,
            dedupe_key=dedupe_key,
        )
        return created is not None

    def queue_telegram(
        self,
        *,
        kind: str,
        chat_id: int,
        message: str,
        organization_id: uuid.UUID | None = None,
        booking_id: uuid.UUID | None = None,
        dedupe_key: str | None = None,
    ) -> bool:
        """Put a Telegram message in the queue. ``False`` if ``dedupe_key`` was already queued."""
        created = self._store.add(
            uuid.uuid4(),
            organization_id,
            booking_id,
            kind,
            channel="telegram",
            status="queued",
            recipient=str(chat_id),
            payload={"text": message},
            dedupe_key=dedupe_key,
        )
        return created is not None

    def queue_notice(
        self,
        *,
        to_email: str,
        subject: str,
        message: str,
        dedupe_key: str,
        organization_id: uuid.UUID | None = None,
        booking_id: uuid.UUID | None = None,
    ) -> bool:
        """A short transactional message (payments, billing)."""
        return self.queue_email(
            kind="notice",
            to_email=to_email,
            template=EmailTemplate.NOTICE,
            context={"subject": subject, "message": message},
            organization_id=organization_id,
            booking_id=booking_id,
            dedupe_key=dedupe_key,
        )

    def queue_password_reset(self, to_email: str, reset_link: str, expiry_minutes: int) -> None:
        self.queue_email(
            kind="auth.password_reset",
            to_email=to_email,
            template=EmailTemplate.PASSWORD_RESET,
            context={"reset_link": reset_link, "expiry_minutes": expiry_minutes},
            dedupe_key=f"password_reset:{uuid.uuid4()}",
        )

    def queue_email_change(self, to_email: str, confirm_link: str, expiry_hours: int) -> None:
        self.queue_email(
            kind="auth.email_change",
            to_email=to_email,
            template=EmailTemplate.EMAIL_CHANGE,
            context={"confirm_link": confirm_link, "expiry_hours": expiry_hours},
            dedupe_key=f"email_change:{uuid.uuid4()}",
        )

    def queue_invitation(
        self,
        to_email: str,
        accept_link: str,
        expiry_hours: int,
        organization_id: uuid.UUID | None = None,
    ) -> None:
        self.queue_email(
            kind="auth.invitation",
            to_email=to_email,
            template=EmailTemplate.INVITATION,
            context={"accept_link": accept_link, "expiry_hours": expiry_hours},
            organization_id=organization_id,
            dedupe_key=f"invitation:{uuid.uuid4()}",
        )

    # ------------------------------------------------------------------
    # Worker side
    # ------------------------------------------------------------------
    def deliver_pending(self) -> BatchResult:
        """Send one batch from each queue (retry / fail bookkeeping is in the store).

        The queues are independent: a Telegram outage never delays e-mail, and the other
        way round.
        """
        done = retried = dead = 0
        channels: list[str] = []
        if self._email_service is not None:
            channels.append("email")
        if self._telegram is not None:
            channels.append("telegram")
        for channel in channels:
            result = self._store.dispatch_queued(
                self._send_queued,
                limit=self._batch_size,
                max_attempts=self._max_attempts,
                backoff=exponential_backoff,
                channel=channel,
            )
            if result.total:
                log.info(
                    "notification.batch",
                    channel=channel,
                    sent=result.done,
                    retried=result.retried,
                    failed=result.dead,
                )
            done, retried, dead = done + result.done, retried + result.retried, dead + result.dead
        return BatchResult(done=done, retried=retried, dead=dead)

    def _send_queued(self, row: dict) -> None:
        """Deliver one queued row through the channel it was queued for."""
        if row.get("channel", "email") == "telegram":
            self._send_telegram(row)
        else:
            self._send_email(row)

    def _send_email(self, row: dict) -> None:
        assert self._email_service is not None
        sent = self._email_service.send_templated(
            EmailTemplate(row["template"]), row["recipient"], row["payload"]
        )
        if not sent:
            raise EmailDeliveryError("mail transport rejected the message")

    def _send_telegram(self, row: dict) -> None:
        assert self._telegram is not None
        chat_id = int(row["recipient"])
        try:
            self._telegram.send_message(chat_id, str(row["payload"]["text"]))
        except TelegramSendError as exc:
            if not exc.permanent:
                raise
            # The user blocked or deleted the bot: stop messaging them and don't retry.
            if self._messaging is not None:
                self._messaging.unlink_chat(chat_id)
            raise PermanentDeliveryError(str(exc)) from None

    def queue_reminders(self, now: datetime | None = None) -> int:
        """Queue reminders (see ``REMINDER_LEADS``) for confirmed bookings; returns how many
        messages were new.

        Idempotent: the dedupe key is ``booking + lead + start time`` so a re-scan
        never double-sends, while a rescheduled booking is reminded again.
        """
        if not (self._bookings and self._customers):
            return 0
        now = now or datetime.now(UTC)
        queued = 0
        for label, lead in REMINDER_LEADS:
            after = max(now, now + lead - REMINDER_CATCH_UP)
            for booking in self._bookings.list_confirmed_starting_between(after, now + lead):
                queued += self._queue_reminder(booking, label)
        if queued:
            log.info("notification.reminders_queued", count=queued)
        return queued

    def _queue_reminder(self, booking: Booking, label: str) -> int:
        assert self._customers is not None
        try:
            customer = self._customers.get(booking.customer_id)
        except DomainError:
            return 0
        key = f"reminder:{booking.id}:{label}:{int(booking.start.timestamp())}"
        kind = f"{text.REMINDER_PREFIX}{label}"
        context = self._booking_context(booking, customer)
        contact = self._customer_contact(customer.id)
        org_id = uuid.UUID(booking.organization_id)
        booking_id = uuid.UUID(booking.id)
        queued = 0
        if customer.email and contact["email_enabled"]:
            queued += self.queue_email(
                kind=kind,
                to_email=customer.email,
                template=EmailTemplate.BOOKING_REMINDER,
                context=context,
                organization_id=org_id,
                booking_id=booking_id,
                dedupe_key=key,
            )
        queued += self._queue_telegram_for(
            contact,
            kind=kind,
            message=text.customer_text(kind, context),
            organization_id=org_id,
            booking_id=booking_id,
            dedupe_key=f"{key}:telegram",
        )
        return queued

    def _booking_context(self, booking: Booking, customer: Any) -> dict[str, str]:
        local_start = booking.start
        tz = self._organization_tz(getattr(booking, "organization_id", None))
        if tz is not None:
            local_start = booking.start.astimezone(tz)
        return {
            "booking_id": booking.id,
            "customer_name": f"{customer.first_name} {customer.last_name}".strip() or "Customer",
            "service_name": self._service_name(booking.service_id),
            "personnel_name": self._personnel_name(booking.personnel_id),
            "date": local_start.strftime("%Y-%m-%d"),
            "time": local_start.strftime("%H:%M %Z"),
            "new_date": local_start.strftime("%Y-%m-%d"),
            "new_time": local_start.strftime("%H:%M %Z"),
        }

    # Name / timezone lookups degrade gracefully: a failed lookup must not stop the
    # e-mail, it falls back to the raw identifier (or the booking's UTC time).
    def _service_name(self, service_id: str) -> str:
        if self._catalog is None:
            return service_id
        try:
            return self._catalog.get(service_id, include_deleted=True).name
        except DomainError:
            return service_id

    def _personnel_name(self, personnel_id: str) -> str:
        if self._personnel is None:
            return personnel_id
        try:
            return self._personnel.get(personnel_id, include_deleted=True).name
        except DomainError:
            return personnel_id

    def _organization_tz(self, organization_id: str | None) -> ZoneInfo | None:
        if self._organizations is None or not isinstance(organization_id, str):
            return None
        try:
            return ZoneInfo(self._organizations.get(organization_id, include_deleted=True).timezone)
        except (DomainError, ValueError, OSError):
            return None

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
                    booking_id=str(r["booking_id"]) if r.get("booking_id") else None,
                    organization_id=str(r["organization_id"]) if r.get("organization_id") else None,
                    kind=r["kind"],
                    channel=r.get("channel", "internal"),
                    status=r.get("status", "sent"),
                    created_at=r["created_at"],
                )
                for r in items
            ],
            next_cursor=next_cursor,
            limit=limit,
        )
