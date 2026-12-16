import logging
from collections.abc import Iterable, MutableMapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from threading import Lock
from zoneinfo import ZoneInfo

from psycopg.errors import ExclusionViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.availability import Schedule, WorkingSpan, load_schedule
from app.domain.booking import ClientData, RecordData, Slot
from app.domain.clock import MINSK
from app.domain.entities import Location, Organization, Record, Service, Staff
from app.domain.errors import ClientBlocked, Conflict, DomainError, NotFound, SlotTaken
from app.domain.events import EventBus, RecordCancelled, RecordChanged, RecordConfirmed, RecordCreated, RecordDeclined
from app.domain.links import Links
from app.domain.ports import Span
from app.domain.scheduling import can_book, free_slots
from app.domain.services.calendar_sync import CalendarSyncService
from app.domain.services.catalog import CatalogService
from app.domain.services.clients import ClientService

log = logging.getLogger(__name__)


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
        slots_cache: tuple[MutableMapping[tuple[int, int, date], tuple[list[Span], list[Span]]], Lock] | None = None,
    ) -> None:
        self.session = session
        self.calendars = calendars
        self.catalog = CatalogService(session)
        self.clients = clients
        self.links = links
        self.bus = bus
        self._slots_cache = slots_cache

    def services(self, org: Organization) -> list[Service]:
        return self.catalog.services(org)

    def staff(self, org: Organization, service_id: int) -> list[Staff]:
        return self.catalog.performers(org, service_id)

    def slots(
        self,
        org: Organization,
        service_id: int,
        staff_id: int | None,
        day: date,
        moving: Record | None = None,
        use_cache: bool = True,
    ) -> list[Slot]:
        """`moving`: the record's own time counts as free."""
        service = self.catalog.service(org, service_id)
        start = datetime.combine(day, time(), MINSK)
        staff = self.catalog.performers(org, service_id, staff_id)
        end = start + timedelta(days=1)
        duration = moving.ends_at - moving.starts_at if moving else timedelta(minutes=service.duration_min)
        if use_cache and moving is None and self._slots_cache is not None:
            spans = self._cached_slot_spans(org, staff, start, end + duration, day)
        else:
            schedule = self.schedule(org, staff, (start, end + duration))
            spans = list(self.slot_spans(schedule, schedule.work, moving.id if moving else None))
        return [
            slot
            for slot in free_slots(
                spans,
                duration,
                max(start, datetime.now(UTC)),
            )
            if slot.starts_at < end
        ]

    def schedule(self, org: Organization, staff: list[Staff], span: Span) -> Schedule:
        return load_schedule(self.session, self.calendars, org, staff, span)

    @staticmethod
    def slot_spans(
        schedule: Schedule, work: list[WorkingSpan], skip_record: int | None = None
    ) -> Iterable[tuple[int, list[Span], list[Span]]]:
        for shift in work:
            yield shift.staff_id, [shift.span], schedule.busy(shift.staff_id, shift.location_id, skip_record)

    def lock_staff(self, staff_ids: set[int]) -> None:
        self.session.execute(select(Staff.id).where(Staff.id.in_(staff_ids)).order_by(Staff.id).with_for_update()).all()

    def _cached_slot_spans(
        self, org: Organization, staff: list[Staff], start: datetime, end: datetime, day: date
    ) -> list[tuple[int, list[Span], list[Span]]]:
        assert self._slots_cache is not None
        cache, lock = self._slots_cache
        cached_days: dict[int, tuple[list[Span], list[Span]]] = {}
        missing: list[Staff] = []
        with lock:
            for member in staff:
                hit = cache.get((org.id, member.id, day))
                if hit is not None:
                    cached_days[member.id] = hit
                else:
                    missing.append(member)
        spans: list[tuple[int, list[Span], list[Span]]] = [
            (member.id, *cached_days[member.id]) for member in staff if member.id in cached_days
        ]
        if missing:
            schedule = self.schedule(org, missing, (start, end))
            spans.extend(self.slot_spans(schedule, schedule.work))
            by_staff: dict[int, tuple[list[Span], list[Span]]] = {}
            location_ids: dict[int, set[int | None]] = {}
            for shift in schedule.work:
                location_ids.setdefault(shift.staff_id, set()).add(shift.location_id)
                hours, busy = by_staff.setdefault(shift.staff_id, ([], []))
                hours.append(shift.span)
                busy.extend(schedule.busy(shift.staff_id, shift.location_id))
            with lock:
                for member in missing:
                    if len(location_ids.get(member.id, set())) <= 1:
                        cache[(org.id, member.id, day)] = by_staff.get(member.id, ([], []))
        return spans

    def _invalidate_cache(self, org_id: int, staff_id: int, starts_at: datetime) -> None:
        if self._slots_cache is None:
            return
        cache, lock = self._slots_cache
        day = starts_at.astimezone(MINSK).date()
        with lock:
            cache.pop((org_id, staff_id, day), None)

    def book(
        self,
        org: Organization,
        service_id: int,
        staff_id: int,
        starts_at: datetime,
        client: ClientData,
        marketing: bool = False,
    ) -> str:
        """Returns the token of the record's link. Public requests still require confirmation."""
        record = self.create_record(org, service_id, staff_id, starts_at, client, marketing=marketing)
        return self.links.record_token(org.id, record.id)

    def create_record(
        self,
        org: Organization,
        service_id: int,
        staff_id: int,
        starts_at: datetime,
        client: ClientData,
        *,
        location_id: int | None = None,
        confirmed: bool = False,
        marketing: bool = False,
    ) -> Record:
        service = self.catalog.service(org, service_id)
        self.lock_staff({staff_id})
        work = self._offered(org, service, staff_id, starts_at, location_id=location_id)
        contact = self.clients.upsert(org.id, client, reject_blocked=True, commit=False)
        if marketing:
            self.clients.consent(id=contact.id, commit=False)
        record = Record(
            staff_id=staff_id,
            service=service,
            client=contact,
            starts_at=starts_at,
            ends_at=starts_at + timedelta(minutes=service.duration_min),
            location_id=work.location_id,
            confirmed_at=datetime.now(UTC) if confirmed else None,
            platform_managed=confirmed or work.shift_id is not None,
        )
        self.session.add(record)
        self._save(record)
        self._invalidate_cache(org.id, staff_id, starts_at)
        self.bus.publish(RecordCreated(org.id, record.data()))
        if confirmed:
            self.bus.publish(RecordConfirmed(org.id, record.data()))
        return record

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
        data = self._remove(booking.record)
        self._invalidate_cache(booking.org.id, data.staff_id, data.starts_at)
        self.bus.publish(RecordCancelled(booking.org.id, data))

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
        if record.client.blocked_at is not None:
            raise ClientBlocked
        old_starts_at = record.starts_at
        self.move_record(booking.org, record, starts_at, record.staff_id, record.location_id)
        self._invalidate_cache(booking.org.id, record.staff_id, old_starts_at)
        self._invalidate_cache(booking.org.id, record.staff_id, starts_at)
        return booking

    def move_record(
        self,
        org: Organization,
        record: Record,
        starts_at: datetime,
        staff_id: int,
        location_id: int | None,
        *,
        from_calendar: bool = False,
    ) -> Record:
        locked = self.session.get(Record, record.id, with_for_update=True, populate_existing=True)
        if locked is None:
            raise NotFound("Запись не найдена")
        record = locked
        old_staff = record.staff
        self.lock_staff({old_staff.id, staff_id})
        staff = self.catalog.staff(org, staff_id)
        duration = record.ends_at - record.starts_at
        work = self._offered(org, record.service, staff_id, starts_at, record, location_id)
        record.starts_at, record.ends_at = starts_at, starts_at + duration
        record.staff = staff
        record.location_id = work.location_id
        record.conflict_ack = None
        record.platform_managed = record.platform_managed or from_calendar or work.shift_id is not None
        self._save(record)
        if old_staff.id != staff_id:
            try:
                self.calendars.erase_from(old_staff, record.event_id)
            except DomainError:
                log.warning("Could not remove record %s from previous master's Google Calendar", record.id)
        self.bus.publish(RecordChanged(org.id, record.data()))
        return record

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
            if not record.platform_managed:
                self.session.rollback()
                raise
            if record.staff.calendar is not None:
                log.warning("Could not mirror record %s to Google Calendar", record.id)
        self.session.commit()

    def _remove(self, record: Record) -> RecordData:
        data = record.data()
        self.session.delete(record)
        self.session.flush()
        try:
            self.calendars.erase(record)
        except DomainError:
            if not record.platform_managed:
                raise
            log.warning("Could not remove record %s from Google Calendar", record.id)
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
        self,
        org: Organization,
        service: Service,
        staff_id: int,
        starts_at: datetime,
        moving: Record | None = None,
        location_id: int | None = None,
    ) -> WorkingSpan:
        zone = MINSK
        if location_id is not None:
            location = self.session.get(Location, location_id)
            if location is not None:
                zone = ZoneInfo(location.timezone)
        start = datetime.combine(starts_at.astimezone(zone).date(), time(), zone)
        staff = self.catalog.performers(org, service.id, staff_id)
        schedule = self.schedule(org, staff, (start, start + timedelta(days=2)))
        duration = moving.ends_at - moving.starts_at if moving else timedelta(minutes=service.duration_min)
        earliest = datetime.now(UTC)
        for work in schedule.work:
            if location_id is not None and work.location_id != location_id:
                continue
            busy = schedule.busy(staff_id, work.location_id, moving.id if moving else None)
            if can_book(work.span, busy, starts_at, duration, earliest):
                return work
        raise SlotTaken
