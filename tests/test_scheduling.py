from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.domain.booking import Slot
from app.domain.scheduling import can_book, free_slots


def test_native_slots_keep_staff_priority_and_source_timezone() -> None:
    minsk = ZoneInfo("Europe/Minsk")
    start = datetime(2030, 4, 3, 10, tzinfo=minsk)
    duration = timedelta(minutes=45)
    work = (start, start + duration)
    other_work = (work[0].astimezone(UTC), work[1].astimezone(UTC))
    days = [(17, [work], []), (2, [other_work], []), (17, [work], [])]

    public = free_slots(days, duration, start)
    assert public == [Slot(17, start)]
    assert public[0].starts_at.tzinfo is minsk
    assert free_slots(days, duration, start, per_staff=True) == [Slot(2, start), Slot(17, start)]


def test_native_booking_checks_microseconds_and_busy_boundaries() -> None:
    start = datetime(2030, 4, 3, 10, tzinfo=UTC)
    duration = timedelta(minutes=30)
    work = (start, start + 3 * duration)
    busy = [(start + duration, start + 2 * duration)]

    assert free_slots([(1, [work], busy)], duration, start) == [Slot(1, start), Slot(1, busy[0][1])]
    assert can_book(work, busy, busy[0][1], duration, start)
    assert not can_book(work, busy, busy[0][1] + timedelta(microseconds=1), duration, start)
    assert not can_book(work, busy, busy[0][0], duration, start)
    assert not can_book(work, busy, start, duration, start + timedelta(microseconds=1))
