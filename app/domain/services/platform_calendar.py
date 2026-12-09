from datetime import datetime
from hashlib import sha256

from psycopg.errors import ExclusionViolation
from sqlalchemy import Select, or_, select
from sqlalchemy.exc import IntegrityError

from app.domain.availability import GoogleBusy, Schedule, overlaps
from app.domain.entities import CalendarEventEntry, CalendarShift, Location, Record, Staff, User, staff_locations
from app.domain.errors import Conflict, Forbidden, NotFound, SlotTaken, Unprocessable
from app.domain.ports import Span
from app.domain.services.booking import BookingService
from app.domain.services.cabinet_access import CabinetAccess


def check_span(starts_at: datetime, ends_at: datetime) -> None:
    if starts_at >= ends_at:
        raise Unprocessable("Окончание должно быть позже начала")


def conflict_key(record: Record, google: list[GoogleBusy], location_id: int | None = None) -> str | None:
    span = record.starts_at, record.ends_at
    if location_id is None:
        location_id = record.location_id
    matching = sorted(
        (busy.key, *[moment.timestamp() for moment in busy.span])
        for busy in google
        if busy.applies(record.staff_id, location_id) and overlaps(busy.span, span)
    )
    return sha256(repr(matching).encode()).hexdigest() if matching else None


class PlatformCalendar:
    def __init__(self, access: CabinetAccess, booking: BookingService) -> None:
        self.access = access
        self.booking = booking
        self.session = access.session
        self.org = access.organization
        self.user = access.user

    @property
    def can_manage(self) -> bool:
        return self.user.role in ("director", "manager")

    def require_manager(self) -> None:
        if not self.can_manage:
            raise Forbidden()

    def location(self, location_id: int) -> Location:
        self.access.scoped_location_ids(location_id)
        return self.session.get_one(Location, location_id)

    def members(self, location_id: int | None, staff_id: int | None) -> list[Staff]:
        location_ids = self.access.scoped_location_ids(location_id)
        query = select(Staff).where(Staff.organization_id == self.org.id)
        if self.user.role == "master":
            query = query.where(Staff.user_id == self.user.id)
        if location_id is not None or self.user.role != "director":
            scoped_staff = select(staff_locations.c.staff_id).where(staff_locations.c.location_id.in_(location_ids))
            query = query.where(Staff.id.in_(scoped_staff))
        if staff_id is not None:
            self.booking.catalog.staff(self.org, staff_id)
            query = query.where(Staff.id == staff_id)
        members = list(self.session.scalars(query.order_by(Staff.id)))
        if staff_id is not None and not members:
            raise Forbidden("Нет доступа к этому мастеру")
        return members

    def snapshot(self, span: Span, location_id: int | None, staff_id: int | None) -> tuple[Schedule, set[int]]:
        check_span(*span)
        members = self.members(location_id, staff_id)
        ids = set(self.access.scoped_location_ids(location_id))
        return self.booking.schedule(self.org, members, span), ids

    def record(self, record_id: int) -> Record:
        self.require_manager()
        query = (
            select(Record)
            .join(Staff)
            .where(Record.id == record_id, Staff.organization_id == self.org.id)
            .with_for_update(of=Record)
        )
        record = self.session.scalar(query)
        if record is None:
            raise NotFound("Запись не найдена")
        if record.location_id is not None:
            self.location(record.location_id)
        elif self.user.role != "director":
            raise Forbidden("У записи не указана доступная точка")
        return record

    def move(self, record: Record, starts_at: datetime, staff_id: int | None, location_id: int | None) -> Record:
        staff_id = staff_id or record.staff_id
        location_id = location_id or record.location_id
        self.members(location_id, staff_id)
        return self.booking.move_record(self.org, record, starts_at, staff_id, location_id, from_calendar=True)

    def active_conflict(self, record: Record) -> str:
        span = record.starts_at, record.ends_at
        schedule = self.booking.schedule(self.org, [record.staff], span)
        key = conflict_key(record, schedule.google)
        if key is None or key == record.conflict_ack:
            raise Conflict("У записи уже нет конфликта")
        return key

    def shift(self, shift_id: int) -> CalendarShift:
        self.require_manager()
        query = (
            select(CalendarShift)
            .join(Staff, Staff.id == CalendarShift.staff_id)
            .where(CalendarShift.id == shift_id, Staff.organization_id == self.org.id)
            .with_for_update(of=CalendarShift)
        )
        shift = self.session.scalar(query)
        if shift is None:
            raise NotFound("Смена или блокировка не найдена")
        self.location(shift.location_id)
        return shift

    def save_shift(self, shift: CalendarShift, previous_staff_id: int | None = None) -> CalendarShift:
        self.require_manager()
        self.members(shift.location_id, shift.staff_id)
        check_span(shift.starts_at, shift.ends_at)
        self.booking.lock_staff({shift.staff_id, previous_staff_id or shift.staff_id})
        if (
            shift.kind == "block"
            and self.session.scalar(
                select(Record.id)
                .where(
                    Record.staff_id == shift.staff_id,
                    Record.starts_at < shift.ends_at,
                    Record.ends_at > shift.starts_at,
                )
                .limit(1)
            )
            is not None
        ):
            raise SlotTaken("Блокировка пересекается с записью")
        self.session.add(shift)
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            if isinstance(error.orig, ExclusionViolation):
                raise SlotTaken("У мастера уже есть смена в это время") from error
            raise
        return shift

    def delete_shift(self, shift_id: int) -> None:
        shift = self.shift(shift_id)
        self.booking.lock_staff({shift.staff_id})
        self.session.delete(shift)
        self.session.commit()

    def event_scope(self) -> Select[tuple[CalendarEventEntry]]:
        return (
            select(CalendarEventEntry)
            .join(User, CalendarEventEntry.author_id == User.id)
            .where(or_(User.id == self.org.owner_id, User.member_organization_id == self.org.id))
        )

    def events(self, span: Span, locations: set[int], location_id: int | None) -> list[CalendarEventEntry]:
        if not self.can_manage:
            return []
        query = self.event_scope().where(CalendarEventEntry.starts_at < span[1], CalendarEventEntry.ends_at > span[0])
        visible = CalendarEventEntry.location_id.in_(locations)
        if location_id is None:
            unassigned = CalendarEventEntry.location_id.is_(None)
            if self.user.role != "director":
                unassigned &= or_(
                    CalendarEventEntry.author_id == self.user.id,
                    CalendarEventEntry.participants.any(User.id == self.user.id),
                )
            visible |= unassigned
        return list(self.session.scalars(query.where(visible)))

    def event(self, event_id: int) -> CalendarEventEntry:
        self.require_manager()
        event = self.session.scalar(
            self.event_scope().where(CalendarEventEntry.id == event_id).with_for_update(of=CalendarEventEntry)
        )
        if event is None:
            raise NotFound("Событие не найдено")
        if event.author_id != self.user.id and self.user.role != "director":
            raise Forbidden()
        if event.location_id is not None:
            self.location(event.location_id)
        return event

    def save_event(self, event: CalendarEventEntry, participant_ids: set[int] | None) -> CalendarEventEntry:
        self.require_manager()
        if event.location_id is not None:
            self.location(event.location_id)
        check_span(event.starts_at, event.ends_at)
        if participant_ids is not None:
            participants = list(
                self.session.scalars(
                    select(User).where(
                        User.id.in_(participant_ids),
                        User.is_active,
                        or_(User.id == self.org.owner_id, User.member_organization_id == self.org.id),
                    )
                )
            )
            if len(participants) != len(participant_ids):
                raise NotFound("Участник не найден")
            event.participants = participants
        self.session.add(event)
        self.session.commit()
        return event

    def delete_event(self, event_id: int) -> None:
        self.session.delete(self.event(event_id))
        self.session.commit()
