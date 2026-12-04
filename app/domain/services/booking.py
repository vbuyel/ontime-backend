import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from psycopg.errors import ExclusionViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.booking import ClientData, RecordData, Slot
from app.domain.clock import MINSK
from app.domain.entities import Location, Organization, Record, Service, Staff, staff_locations
from app.domain.errors import Conflict, DomainError, NotFound, SlotTaken
from app.domain.events import EventBus, RecordCancelled, RecordChanged, RecordConfirmed, RecordCreated, RecordDeclined
from app.domain.links import Links
from app.domain.ports import Span
from app.domain.services.calendar_sync import CalendarSyncService
from app.domain.services.catalog import CatalogService
from app.domain.services.clients import ClientService

log = logging.getLogger(__name__)

STEP = timedelta(minutes=15)


def subtract(spans: list[Span], cut: Span) -> list[Span]:
    return [
        piece
        for start, end in spans
        for piece in ((start, min(end, cut[0])), (max(start, cut[1]), end))
        if piece[0] < piece[1]
    ]


def free_slots(
    days: Iterable[tuple[int, list[Span], list[Span]]], duration: timedelta, earliest: datetime
) -> list[Slot]:
    """Starts every 15 min from the beginning of a working span that fit it, overlap nothing busy and are not before
    `earliest`. One slot per time: the first master wins."""
    slots: dict[datetime, Slot] = {}
    for staff_id, hours, busy in days:
        for start, end in hours:
            moment = start
            while moment + duration <= end:
                if moment >= earliest and all(
                    moment + duration <= b_start or moment >= b_end for b_start, b_end in busy
                ):
                    slots.setdefault(moment, Slot(staff_id, moment))
                moment += STEP
    return sorted(slots.values(), key=lambda slot: slot.starts_at)


@dataclass(frozen=True)
class Booking:
    """A record as its client sees it through the record's link."""

    org: Organization
    record: Record


class BookingService:
    """The `/b/:slug` wizard, the `/c/:token` page and the AI administrator. Free time is a master's working hours
    minus everything busy in their Google calendar; the database refuses a second record over the same time, so of two
    clients booking it at once only the first gets it. A record is reached only through its signed link. A new record
    waits for the owner: confirmed, declined, or declined by itself once `confirm_by` passes; it holds its time till
    then."""

    def __init__(
        self,
        session: Session,
        calendars: CalendarSyncService,
        clients: ClientService,
        links: Links,
        bus: EventBus,
    ) -> None:
        self.session = session
        self.calendars = calendars
        self.catalog = CatalogService(session)
        self.clients = clients
        self.links = links
        self.bus = bus

    def services(self, org: Organization) -> list[Service]:
        return self.catalog.services(org)

    def staff(self, org: Organization, service_id: int) -> list[Staff]:
        return self.catalog.performers(org, service_id)

    def slots(
        self, org: Organization, service_id: int, staff_id: int | None, day: date, moving: Record | None = None
    ) -> list[Slot]:
        """`moving`: the record's own time counts as free."""
        service = self.catalog.service(org, service_id)
        start = datetime.combine(day, time(), MINSK)
        staff = self.catalog.performers(org, service_id, staff_id)
        days = self.calendars.hours_and_busy(org.id, staff, start, start + timedelta(days=1))
        if moving is not None and moving.staff_id in days:
            hours, busy = days[moving.staff_id]
            days[moving.staff_id] = hours, subtract(busy, (moving.starts_at, moving.ends_at))
        return free_slots(
            ((staff_id, *days[staff_id]) for staff_id in (member.id for member in staff) if staff_id in days),
            timedelta(minutes=service.duration_min),
            datetime.now(UTC),
        )

    def book(
        self,
        org: Organization,
        service_id: int,
        staff_id: int,
        starts_at: datetime,
        client: ClientData,
        marketing: bool = False,
    ) -> str:
        """Returns the token of the record's link. `marketing`: the client ticked «Получать акции и новости»."""
        service = self.catalog.service(org, service_id)
        self._offered(org, service_id, staff_id, starts_at)
        contact = self.clients.upsert(org.id, client)
        if marketing:
            self.clients.consent(id=contact.id)
        ends_at = starts_at + timedelta(minutes=service.duration_min)
        locations = list(
            self.session.scalars(
                select(Location.id)
                .join(staff_locations)
                .where(staff_locations.c.staff_id == staff_id, Location.organization_id == org.id, Location.is_active)
                .limit(2)
            )
        )
        record = Record(
            staff_id=staff_id,
            service=service,
            client=contact,
            starts_at=starts_at,
            ends_at=ends_at,
            location_id=locations[0] if len(locations) == 1 else None,
        )
        self.session.add(record)
        self._save(record)
        self.bus.publish(RecordCreated(org.id, record.data()))
        return self.links.record_token(org.id, record.id)

    def get(self, token: str) -> Booking:
        found = self.links.read_record_token(token)
        org = self.session.get(Organization, found[0]) if found else None
        if found is None or org is None:
            raise NotFound("Ссылка недействительна")
        record = self.session.get(Record, found[1])
        if record is None or record.staff.organization_id != org.id:
            raise NotFound("Запись отменена")
        return Booking(org, record)

    def cancel(self, token: str) -> None:
        booking = self._upcoming(token)
        self.bus.publish(RecordCancelled(booking.org.id, self._remove(booking.record)))

    def pending(self, org: Organization) -> list[Record]:
        query = (
            select(Record)
            .join(Staff)
            .where(Staff.organization_id == org.id, Record.confirmed_at.is_(None))
            .order_by(Record.starts_at)
        )
        return list(self.session.scalars(query))

    def confirm(self, org: Organization, record_id: int) -> None:
        record = self._pending(org, record_id)
        record.confirmed_at = datetime.now(UTC)
        self._save(record)  # the event loses its «Заявка» mark
        self.bus.publish(RecordConfirmed(org.id, record.data()))

    def decline(self, org: Organization, record_id: int) -> None:
        self.bus.publish(RecordDeclined(org.id, self._remove(self._pending(org, record_id))))

    def expire(self, now: datetime) -> None:
        """Declines every record whose owner let `confirm_by` pass; run every minute."""
        due = select(Record).where(Record.confirmed_at.is_(None), Record.confirm_by <= now)
        for record in self.session.scalars(due).all():
            org_id = record.staff.organization_id
            try:
                self.bus.publish(RecordDeclined(org_id, self._remove(record), expired=True))
            except DomainError:  # Google is down: the next run retries
                self.session.rollback()
                log.exception("Record %s failed to expire", record.id)

    def move(self, token: str, starts_at: datetime) -> Booking:
        """To another time with the same master."""
        booking = self._upcoming(token)
        record = booking.record
        self._offered(booking.org, record.service_id, record.staff_id, starts_at, record)
        record.starts_at, record.ends_at = starts_at, starts_at + (record.ends_at - record.starts_at)
        self._save(record)
        self.bus.publish(RecordChanged(booking.org.id, record.data()))
        return booking

    def _save(self, record: Record) -> None:
        """Writes the record to the database, then to Google; a time taken meanwhile raises SlotTaken."""
        try:
            self.session.flush()
        except IntegrityError as error:
            self.session.rollback()
            if isinstance(error.orig, ExclusionViolation):
                raise SlotTaken from None
            raise
        try:
            self.calendars.write(record)
        except DomainError:
            self.session.rollback()
            raise
        self.session.commit()

    def _remove(self, record: Record) -> RecordData:
        data = record.data()
        self.session.delete(record)
        self.session.flush()
        self.calendars.erase(record)
        self.session.commit()
        return data

    def _pending(self, org: Organization, record_id: int) -> Record:
        record = self.session.get(Record, record_id)
        if record is None or record.staff.organization_id != org.id:
            raise NotFound("Заявка уже закрыта: клиент отменил её или истёк срок подтверждения")
        if record.confirmed_at is not None:
            raise Conflict("Запись уже подтверждена")
        return record

    def _upcoming(self, token: str) -> Booking:
        booking = self.get(token)
        if booking.record.starts_at <= datetime.now(UTC):
            raise DomainError("Эта запись уже прошла, её нельзя изменить")
        return booking

    def _offered(
        self, org: Organization, service_id: int, staff_id: int, starts_at: datetime, moving: Record | None = None
    ) -> None:
        day = starts_at.astimezone(MINSK).date()
        if not any(slot.starts_at == starts_at for slot in self.slots(org, service_id, staff_id, day, moving)):
            raise SlotTaken
