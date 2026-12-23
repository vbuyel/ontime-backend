"""Adapt calendar datetimes to the native scheduling engine."""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from app.domain import _scheduling
from app.domain.booking import Slot
from app.domain.ports import Span

from . import dates

STEP = timedelta(minutes=15)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TICK = timedelta(microseconds=1)

type _Bounds = tuple[int, int]
type _InputWindow = tuple[int, _Bounds, list[_Bounds]]

_ticks = dates.ticks


def _bounds(span: Span) -> _Bounds:
    return dates.bounds(span)


def _window(staff_id: int, work: Span, busy: list[Span]) -> _InputWindow:
    return staff_id, _bounds(work), dates.intervals(busy)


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
    return dates.slots(windows, matches, Slot)


def can_book(work: Span, busy: list[Span], starts_at: datetime, duration: timedelta, earliest: datetime) -> bool:
    return _scheduling.can_book(
        _bounds(work),
        dates.intervals(busy),
        _ticks(starts_at),
        duration // _TICK,
        _ticks(earliest),
        STEP // _TICK,
    )
