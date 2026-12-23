from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, status
from pydantic import AwareDatetime

from app.api.cabinet_schemas import Id
from app.api.calendar_schemas import (
    CalendarBookingIn,
    CalendarOut,
    CalendarSlot,
    CalendarSummary,
    CalendarType,
    ConflictIn,
    DateRange,
    EventIn,
    EventOut,
    EventPatch,
    MoveBookingIn,
    MoveConflictIn,
    ShiftIn,
    ShiftPatch,
)
from app.api.deps import PlatformCalendarDep
from app.domain.availability import Schedule, WorkingSpan
from app.domain.booking import ClientData
from app.domain.entities import CalendarEventEntry, CalendarShift, Record
from app.domain.errors import NotFound
from app.domain.location_slots import LocationSlots
from app.domain.ports import Span
from app.domain.scheduling import STEP, free_slots
from app.domain.services.booking import BookingService
from app.domain.services.platform_calendar import conflict_key

router = APIRouter(prefix="/calendar")

COLORS: dict[CalendarType, str] = {
    "booking": "#2563EB",
    "shift": "#16A34A",
    "block": "#EA580C",
    "org_event": "#7C3AED",
    "google_busy": "#6B7280",
}


def record_out(record: Record, can_edit: bool, has_conflict: bool = False) -> EventOut:
    return EventOut(
        id=f"booking:{record.id}",
        entity_id=record.id,
        type="booking",
        color=COLORS["booking"],
        title=f"{record.service.title} — {record.client.name}",
        starts_at=record.starts_at,
        ends_at=record.ends_at,
        location_id=record.location_id,
        staff_id=record.staff_id,
        status="confirmed" if record.confirmed_at else "pending",
        can_edit=can_edit,
        has_conflict=has_conflict,
        meta={"service_id": record.service_id, "client_name": record.client.name, "client_phone": record.client.phone},
    )


def work_out(work: WorkingSpan, can_edit: bool, kind: CalendarType = "shift") -> EventOut:
    key = f"{kind}:{work.shift_id}" if work.shift_id else f"shift:google:{work.staff_id}:{work.span[0].timestamp()}"
    return EventOut(
        id=key,
        entity_id=work.shift_id,
        type=kind,
        color=COLORS[kind],
        title=work.title or ("Смена" if kind == "shift" else "Блокировка"),
        starts_at=work.span[0],
        ends_at=work.span[1],
        staff_id=work.staff_id,
        location_id=work.location_id,
        status="scheduled",
        can_edit=can_edit and work.shift_id is not None,
    )


def shift_out(shift: CalendarShift, can_edit: bool) -> EventOut:
    kind = "block" if shift.kind == "block" else "shift"
    work = WorkingSpan(shift.staff_id, shift.location_id, (shift.starts_at, shift.ends_at), shift.id, shift.title)
    return work_out(work, can_edit, kind)


def event_out(event: CalendarEventEntry, can_edit: bool) -> EventOut:
    return EventOut(
        id=f"org_event:{event.id}",
        entity_id=event.id,
        type="org_event",
        color=COLORS["org_event"],
        title=event.title,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        location_id=event.location_id,
        status="scheduled",
        can_edit=can_edit,
        meta={
            "author_id": event.author_id,
            "participant_ids": sorted(user.id for user in event.participants),
            "description": event.description,
        },
    )


def clipped_work(shift: WorkingSpan, span: Span) -> WorkingSpan:
    left, right = shift.span
    steps = -((left - span[0]) // STEP)
    return WorkingSpan(
        shift.staff_id, shift.location_id, (left + max(steps, 0) * STEP, min(right, span[1])), shift.shift_id
    )


def minutes(span: Span, bounds: Span) -> float:
    return max(0, (min(span[1], bounds[1]) - max(span[0], bounds[0])).total_seconds() / 60)


def summarize(
    schedule: Schedule, work: list[WorkingSpan], records: list[Record], span: Span, conflicts: int
) -> CalendarSummary:
    now = max(datetime.now(UTC), span[0])
    staff_work: dict[int, list[WorkingSpan]] = defaultdict(list)
    for shift in work:
        staff_work[shift.staff_id].append(shift)
    available = sum(
        len(free_slots(BookingService.slot_spans(schedule, [clipped_work(s, span) for s in shifts]), STEP, now))
        for shifts in staff_work.values()
    )
    capacity = sum(minutes(shift.span, span) for shift in work)
    occupied = sum(
        minutes((record.starts_at, record.ends_at), (max(shift.span[0], span[0]), min(shift.span[1], span[1])))
        for record in records
        for shift in staff_work[record.staff_id]
        if record.location_id == shift.location_id or record.location_id is None
    )
    return CalendarSummary(
        bookings_count=len(records),
        free_slots_count=available,
        load_pct=min(100, round(occupied / capacity * 100)) if capacity else 0,
        conflicts_count=conflicts,
    )


@router.get("")
def calendar(
    platform: PlatformCalendarDep,
    starts_at: AwareDatetime,
    ends_at: AwareDatetime,
    location_id: Id | None = None,
    staff_id: Id | None = None,
    types: Annotated[list[CalendarType] | None, Query()] = None,
) -> CalendarOut:
    span = starts_at, ends_at
    schedule, locations = platform.snapshot(span, location_id, staff_id)
    all_locations = platform.user.role == "director" and location_id is None
    work = [
        shift
        for shift in schedule.work
        if shift.location_id in locations or (shift.location_id is None and all_locations)
    ]
    records = [
        record
        for record in schedule.records
        if record.location_id in locations or (record.location_id is None and all_locations)
    ]
    blocks = [block for block in schedule.blocks if block.location_id in locations]
    events: list[EventOut] = []
    conflicts = 0
    for record in records:
        key = conflict_key(record, schedule.google)
        active = key is not None and key != record.conflict_ack
        events.append(record_out(record, platform.can_manage, active))
        conflicts += int(active)
    events.extend(work_out(item, platform.can_manage) for item in work)
    events.extend(shift_out(block, platform.can_manage) for block in blocks)
    staff_user = platform.members(location_id, staff_id)[0].user_id if staff_id is not None else None
    events.extend(
        event_out(event, platform.user.role == "director" or platform.user.id == event.author_id)
        for event in platform.events(span, locations, location_id)
        if staff_id is None or staff_user in {event.author_id, *(user.id for user in event.participants)}
    )
    if platform.can_manage:
        for busy in schedule.google:
            if busy.location_ids is not None and not locations.intersection(busy.location_ids):
                continue
            events.append(
                EventOut(
                    id=busy.key,
                    entity_id=busy.entity_id,
                    type="google_busy",
                    source="google",
                    color=COLORS["google_busy"],
                    title="Занято (Google Календарь)",
                    starts_at=busy.span[0],
                    ends_at=busy.span[1],
                    staff_id=busy.staff_id,
                    status="busy",
                    meta={"google_calendar_id": busy.calendar_id} if busy.user_id in (None, platform.user.id) else {},
                )
            )
    return CalendarOut(
        range=DateRange(starts_at=starts_at, ends_at=ends_at),
        summary=summarize(schedule, work, records, span, conflicts),
        events=sorted(
            (event for event in events if types is None or event.type in types), key=lambda e: (e.starts_at, e.id)
        ),
    )


@router.get("/slots")
def slots(
    platform: PlatformCalendarDep, day: date, service_id: Id, location_id: Id | None = None, staff_id: Id | None = None
) -> list[CalendarSlot]:
    service = platform.booking.catalog.service(platform.org, service_id)
    members = [
        member for member in platform.members(location_id, staff_id) if member.is_active and service in member.services
    ]
    now, duration = datetime.now(UTC), timedelta(minutes=service.duration_min)
    if location_id is not None:
        result: list[CalendarSlot] = []
        location = platform.location(location_id)
        start = datetime.combine(day, time(), ZoneInfo(location.timezone))
        end = start + timedelta(days=1)
        schedule = platform.booking.schedule(platform.org, members, (start, end + duration))
        work = [
            clipped_work(shift, (start, end + duration)) for shift in schedule.work if shift.location_id == location.id
        ]
        available = free_slots(BookingService.slot_spans(schedule, work), duration, max(start, now), per_staff=True)
        result.extend(
            CalendarSlot(staff_id=slot.staff_id, starts_at=slot.starts_at, location_id=location.id)
            for slot in available
            if slot.starts_at < end
        )
        return result

    search = LocationSlots(platform.access.locations(), day, now, duration)
    if not members or (bounds := search.bounds) is None:
        return []
    schedule = platform.booking.schedule(platform.org, members, bounds)
    return [CalendarSlot(staff_id=staff, location_id=site, starts_at=at) for staff, site, at in search.slots(schedule)]


@router.post("/bookings", status_code=status.HTTP_201_CREATED)
def book(body: CalendarBookingIn, platform: PlatformCalendarDep) -> EventOut:
    platform.require_manager()
    platform.members(body.location_id, body.staff_id)
    record = platform.booking.create_record(
        platform.org,
        body.service_id,
        body.staff_id,
        body.starts_at,
        ClientData(body.client_name, body.client_phone, body.client_email),
        location_id=body.location_id,
        confirmed=True,
    )
    return record_out(record, True)


@router.patch("/bookings/{record_id}/move")
def move_booking(record_id: Id, body: MoveBookingIn, platform: PlatformCalendarDep) -> EventOut:
    return record_out(platform.move(platform.record(record_id), body.starts_at, body.staff_id, body.location_id), True)


@router.post("/shifts", status_code=status.HTTP_201_CREATED)
def create_shift(body: ShiftIn, platform: PlatformCalendarDep) -> EventOut:
    return shift_out(platform.save_shift(CalendarShift(**body.model_dump())), True)


@router.patch("/shifts/{shift_id}")
def update_shift(shift_id: Id, body: ShiftPatch, platform: PlatformCalendarDep) -> EventOut:
    shift = platform.shift(shift_id)
    previous = shift.staff_id
    with platform.session.no_autoflush:
        for key, value in body.model_dump(exclude_unset=True).items():
            setattr(shift, key, value)
        platform.save_shift(shift, previous)
    return shift_out(shift, True)


@router.delete("/shifts/{shift_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_shift(shift_id: Id, platform: PlatformCalendarDep) -> None:
    platform.delete_shift(shift_id)


@router.post("/events", status_code=status.HTTP_201_CREATED)
def create_event(body: EventIn, platform: PlatformCalendarDep) -> EventOut:
    event = CalendarEventEntry(author_id=platform.user.id, **body.model_dump(exclude={"participant_ids"}))
    return event_out(platform.save_event(event, body.participant_ids), True)


@router.patch("/events/{event_id}")
def update_event(event_id: Id, body: EventPatch, platform: PlatformCalendarDep) -> EventOut:
    event = platform.event(event_id)
    with platform.session.no_autoflush:
        for key, value in body.model_dump(exclude_unset=True, exclude={"participant_ids"}).items():
            setattr(event, key, value)
        platform.save_event(event, body.participant_ids)
    return event_out(event, True)


@router.delete("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event(event_id: Id, platform: PlatformCalendarDep) -> None:
    platform.delete_event(event_id)


@router.post("/conflicts/{event_id}/resolve")
def resolve(event_id: str, body: ConflictIn, platform: PlatformCalendarDep) -> EventOut:
    key = event_id.removeprefix("booking:")
    if len(key) > 19 or not key.isascii() or not key.isdecimal() or not 0 < int(key) <= 2**63 - 1:
        raise NotFound("Конфликт не найден")
    record_id = int(key)
    record = platform.record(record_id)
    active = platform.active_conflict(record)
    if isinstance(body, MoveConflictIn):
        return record_out(platform.move(record, body.starts_at, body.staff_id, body.location_id), True)
    record.conflict_ack = active
    platform.session.commit()
    return record_out(record, True)
