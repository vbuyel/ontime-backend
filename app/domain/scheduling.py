"""Adapt calendar datetimes to the native scheduling engine."""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from app.domain import _calendar_import, _scheduling
from app.domain.booking import Slot
from app.domain.ports import CalendarEvent, Span

STEP = timedelta(minutes=15)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TICK = timedelta(microseconds=1)

type _Bounds = tuple[int, int]
type _InputWindow = tuple[int, _Bounds, list[_Bounds]]
type LocatedSpan = tuple[int, int | None, Span]
type ScopedBusySpan = tuple[Span, int | None, frozenset[int] | None]


def _ticks(at: datetime) -> int:
    return (at - _EPOCH) // _TICK


def _bounds(span: Span) -> _Bounds:
    return _ticks(span[0]), _ticks(span[1])


class ConflictBatch:
    """Group calendar reads while retaining a separate result for each Google event."""

    def __init__(self, events: list[Span]) -> None:
        self._events = events
        self._batch = _scheduling.ConflictBatch([_bounds(event) for event in events])

    def windows(self) -> list[Span]:
        return [(self._events[left][0], self._events[right][1]) for left, right in self._batch.windows()]

    def matches(self, bookings: Iterable[Span]) -> list[tuple[int, int]]:
        return self._batch.matches([_bounds(booking) for booking in bookings])


def _window(staff_id: int, work: Span, busy: list[Span]) -> _InputWindow:
    return staff_id, _bounds(work), [_bounds(block) for block in busy]


def plan_calendar_import(
    changes: dict[str, CalendarEvent | None], saved: Iterable[tuple[str, datetime, datetime]], *, full: bool
) -> _calendar_import.ImportPlan:
    return _calendar_import.plan_import(
        [
            (key, _bounds((event.starts_at, event.ends_at)) if event is not None else None)
            for key, event in changes.items()
        ],
        {key: _bounds((start, end)) for key, start, end in saved},
        full=full,
    )


def free_slots(
    days: Iterable[tuple[int, list[Span], list[Span]]],
    duration: timedelta,
    earliest: datetime,
    *,
    per_staff: bool = False,
) -> list[Slot]:
    windows = [(staff_id, work, busy) for staff_id, shifts, busy in days for work in shifts]
    matches = _scheduling.free_slots(
        [_window(staff_id, work, busy) for staff_id, work, busy in windows],
        duration // _TICK,
        _ticks(earliest),
        STEP // _TICK,
        per_staff,
    )
    return [
        Slot(windows[index][0], (_EPOCH + ticks * _TICK).astimezone(windows[index][1][0].tzinfo))
        for index, ticks in matches
    ]


def can_book(work: Span, busy: list[Span], starts_at: datetime, duration: timedelta, earliest: datetime) -> bool:
    return _scheduling.can_book(
        _bounds(work),
        [_bounds(block) for block in busy],
        _ticks(starts_at),
        duration // _TICK,
        _ticks(earliest),
        STEP // _TICK,
    )


def working_minutes(shifts: list[Span], bounds: Span) -> int:
    return _scheduling.working_minutes([_bounds(shift) for shift in shifts], _bounds(bounds))


def calendar_workload(
    shifts: Iterable[LocatedSpan], bookings: Iterable[LocatedSpan], bounds: Span
) -> tuple[float, float]:
    return _scheduling.calendar_workload(
        [(staff, location, _bounds(span)) for staff, location, span in shifts],
        [(staff, location, _bounds(span)) for staff, location, span in bookings],
        _bounds(bounds),
    )


class BusyIndex:
    def __init__(self, blocks: Iterable[ScopedBusySpan]) -> None:
        self._index = _scheduling.BusyIndex(
            [
                (_bounds(span), staff, list(locations) if locations is not None else None)
                for span, staff, locations in blocks
            ]
        )

    def matching(self, staff_id: int, location_id: int | None, span: Span | None = None) -> list[int]:
        return self._index.matching(staff_id, location_id, _bounds(span) if span is not None else None)


type StaffDay = tuple[list[Span], list[Span]]


def nearest_openings(days: list[tuple[int, list[int], StaffDay]], earliest: datetime) -> dict[int, datetime]:
    """Return each organization's first opening in the timezone of the selected shift."""
    minute = timedelta(minutes=1) // _TICK
    openings = _scheduling.nearest_openings(
        [
            (org, [duration * minute for duration in durations], list(map(_bounds, shifts)), list(map(_bounds, busy)))
            for org, durations, (shifts, busy) in days
        ],
        _ticks(earliest),
        STEP // _TICK,
    )
    result = {}
    for org, (member, shift, ticks) in openings.items():
        hours, _ = days[member][2]
        result[org] = (_EPOCH + ticks * _TICK).astimezone(hours[shift][0].tzinfo)
    return result


class Availability:
    """A read-only schedule for one search. Indices refer to the caller's original shift order."""

    def __init__(
        self,
        shifts: Iterable[LocatedSpan],
        local: Iterable[tuple[int, int | None, Span]],
        google: BusyIndex,
        moving: int | None = None,
        cached: dict[int, StaffDay] | None = None,
    ) -> None:
        hits = cached or {}
        self._shifts = [(staff, None, span) for staff, (hours, _) in hits.items() for span in hours]
        self._shifts.extend(shifts)
        self._plan = _scheduling.Availability(
            [(staff, location, _bounds(span)) for staff, location, span in self._shifts],
            [(staff, record, _bounds(span)) for staff, record, span in local],
            google._index,
            moving,
            {staff: [_bounds(span) for span in busy] for staff, (_, busy) in hits.items()},
        )

    def cache_day(self, staff_id: int) -> StaffDay | None:
        day = self._plan.cache_day(staff_id)
        if day is None:
            return None
        indices, busy = day
        return [self._shifts[i][2] for i in indices], [
            (_EPOCH + start * _TICK, _EPOCH + end * _TICK) for start, end in busy
        ]

    def slots(self, duration: timedelta, earliest: datetime, end: datetime, *, per_staff: bool = False) -> list[Slot]:
        matches = self._plan.slots(duration // _TICK, _ticks(earliest), STEP // _TICK, _ticks(end), per_staff)
        return [
            Slot(self._shifts[i][0], (_EPOCH + value * _TICK).astimezone(self._shifts[i][2][0].tzinfo))
            for i, value in matches
        ]

    def count(self, earliest: datetime, end: datetime) -> int:
        return self._plan.count(_ticks(earliest), _ticks(end), STEP // _TICK)

    def offered(
        self, staff: int, location: int | None, start: datetime, duration: timedelta, earliest: datetime
    ) -> int | None:
        return self._plan.offered(staff, location, _ticks(start), duration // _TICK, _ticks(earliest), STEP // _TICK)
