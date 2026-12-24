from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.domain.entities import (
    CalendarShift,
    ExternalBusySlot,
    Location,
    Organization,
    Record,
    Staff,
    User,
    UserGoogleCredential,
    manager_locations,
    staff_locations,
)
from app.domain.ports import Span
from app.domain.scheduling import Availability, BusyIndex, StaffDay
from app.domain.services.calendar_sync import CalendarSyncService


@dataclass(frozen=True)
class WorkingSpan:
    staff_id: int
    location_id: int | None
    span: Span
    shift_id: int | None = None
    title: str | None = None


@dataclass(frozen=True)
class GoogleBusy:
    key: str
    span: Span
    staff_id: int | None
    location_ids: frozenset[int] | None = None
    entity_id: int | None = None
    calendar_id: str | None = None
    user_id: int | None = None


def staff_location_ids(session: Session, org: Organization, staff_ids: list[int]) -> dict[int, set[int]]:
    locations: dict[int, set[int]] = defaultdict(set)
    rows = session.execute(
        select(staff_locations.c.staff_id, staff_locations.c.location_id)
        .join(Location, Location.id == staff_locations.c.location_id)
        .where(staff_locations.c.staff_id.in_(staff_ids), Location.organization_id == org.id, Location.is_active)
    )
    for staff_id, location_id in rows:
        locations[staff_id].add(location_id)
    return locations


@dataclass(frozen=True)
class Schedule:
    work: list[WorkingSpan]
    blocks: list[CalendarShift]
    records: list[Record]
    google: tuple[GoogleBusy, ...]

    @cached_property
    def _google_index(self) -> BusyIndex:
        return BusyIndex((event.span, event.staff_id, event.location_ids) for event in self.google)

    def google_busy_for(self, staff_id: int, location_id: int | None, span: Span | None = None) -> list[GoogleBusy]:
        return [self.google[index] for index in self._google_index.matching(staff_id, location_id, span)]

    def availability(
        self,
        work: list[WorkingSpan] | None = None,
        *,
        moving: int | None = None,
        cached: dict[int, StaffDay] | None = None,
    ) -> Availability:
        shifts = self.work if work is None else work
        blocks = [(block.staff_id, None, (block.starts_at, block.ends_at)) for block in self.blocks]
        records = [(record.staff_id, record.id, (record.starts_at, record.ends_at)) for record in self.records]
        return Availability(
            ((shift.staff_id, shift.location_id, shift.span) for shift in shifts),
            blocks + records,
            self._google_index,
            moving,
            cached,
        )


def load_schedule(
    session: Session, calendars: CalendarSyncService, org: Organization, staff: list[Staff], span: Span
) -> Schedule:
    if not staff:
        return Schedule([], [], [], ())
    start, end = span
    ids = [member.id for member in staff]
    locations = staff_location_ids(session, org, ids)
    native = set(
        session.scalars(
            select(CalendarShift.staff_id)
            .where(CalendarShift.staff_id.in_(ids), CalendarShift.kind == "shift")
            .distinct()
        )
    )
    shifts = list(
        session.scalars(
            select(CalendarShift)
            .where(CalendarShift.staff_id.in_(ids), CalendarShift.starts_at < end, CalendarShift.ends_at > start)
            .order_by(CalendarShift.starts_at, CalendarShift.id)
        )
    )
    records = list(
        session.scalars(
            select(Record)
            .options(joinedload(Record.client), joinedload(Record.service))
            .where(Record.staff_id.in_(ids), Record.starts_at < end, Record.ends_at > start)
        )
    )
    work = [
        WorkingSpan(shift.staff_id, shift.location_id, (shift.starts_at, shift.ends_at), shift.id, shift.title)
        for shift in shifts
        if shift.kind == "shift" and shift.location_id in locations[shift.staff_id]
    ]
    hours, master_busy = calendars.schedule(org.id, staff, start, end, native)
    for staff_id, spans in hours.items():
        assigned = locations.get(staff_id, set())
        location_id = next(iter(assigned)) if len(assigned) == 1 else None
        work.extend(WorkingSpan(staff_id, location_id, hours_span) for hours_span in spans)
    google = [
        GoogleBusy(
            f"google:staff:{staff_id}:{event_id}",
            busy_span,
            staff_id,
            entity_id=int(sha256(f"{staff_id}:{event_id}".encode()).hexdigest()[:15], 16),
            calendar_id=calendar_id,
        )
        for staff_id, calendar_id, event_id, busy_span in master_busy
    ]
    google.extend(personal_busy(session, org, ids, span))
    return Schedule(work, [shift for shift in shifts if shift.kind == "block"], records, tuple(google))


def personal_busy(session: Session, org: Organization, staff_ids: list[int], span: Span) -> list[GoogleBusy]:
    start, end = span
    rows = session.execute(
        select(ExternalBusySlot, UserGoogleCredential.calendar_id, User.role)
        .join(UserGoogleCredential, ExternalBusySlot.user_id == UserGoogleCredential.user_id)
        .join(User, User.id == ExternalBusySlot.user_id)
        .where(
            UserGoogleCredential.sync_enabled,
            User.is_active,
            (User.id == org.owner_id) | (User.member_organization_id == org.id),
            ExternalBusySlot.starts_at < end,
            ExternalBusySlot.ends_at > start,
        )
    ).all()
    if not rows:
        return []
    users = {slot.user_id for slot, _, _ in rows}
    linked = dict(
        session.execute(
            select(Staff.user_id, Staff.id).where(Staff.organization_id == org.id, Staff.user_id.in_(users))
        ).all()
    )
    locations: dict[int, set[int]] = defaultdict(set)
    for user_id, location_id in session.execute(
        select(manager_locations.c.manager_id, manager_locations.c.location_id).where(
            manager_locations.c.manager_id.in_(users)
        )
    ):
        locations[user_id].add(location_id)
    return [
        GoogleBusy(
            f"google:{slot.id}",
            (slot.starts_at, slot.ends_at),
            linked.get(slot.user_id),
            frozenset(locations[slot.user_id]) if role == "manager" and slot.user_id not in linked else None,
            slot.id,
            calendar_id,
            slot.user_id,
        )
        for slot, calendar_id, role in rows
        if slot.user_id not in linked or linked[slot.user_id] in staff_ids
    ]
