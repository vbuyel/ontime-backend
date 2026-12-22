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


def _ticks(at: datetime) -> int:
    return (at - _EPOCH) // _TICK


def _bounds(span: Span) -> _Bounds:
    return _ticks(span[0]), _ticks(span[1])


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
