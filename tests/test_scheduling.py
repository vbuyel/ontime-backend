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


def test_overlapping_blocks_keep_the_original_grid_and_half_open_boundaries() -> None:
    start = datetime(2030, 5, 7, 9, 5, tzinfo=UTC)
    minute = timedelta(minutes=1)
    work = (start, start + 120 * minute)
    busy = [(start + i * minute, start + j * minute) for i, j in [(46, 61), (30, 45), (34, 52), (30, 45)]]
    days = [(7, [work], busy)]
    slots = free_slots(days, 30 * minute, start)
    assert slots == [Slot(7, start + offset * minute) for offset in (0, 75, 90)]
    assert free_slots(days, 30 * minute, start + timedelta(microseconds=1)) == slots[1:]


def test_day_cache_merges_blocks_and_preserves_shift_timezone() -> None:
    from app.domain.scheduling import Availability, BusyIndex

    start = datetime(2030, 4, 3, 10, tzinfo=ZoneInfo("Europe/Minsk"))
    step = timedelta(minutes=15)
    shifts = [(3, 10, (start, start + 3 * step)), (3, 10, (start + 4 * step, start + 8 * step))]
    external = BusyIndex([((start, start + step), None, frozenset({10}))])
    local = [(3, 7, (start + step, start + 2 * step)), (3, None, (start + 5 * step, start + 6 * step))]
    plan = Availability(shifts, local, external)
    cached = plan.cache_day(3)
    assert cached is not None
    assert len(cached[0]) == 2 and len(cached[1]) == 2
    hits = Availability([], [], BusyIndex([]), cached={3: cached})
    expected = [Slot(3, start + i * step) for i in (2, 4, 6, 7)]
    assert plan.slots(step, start, start + 8 * step) == hits.slots(step, start, start + 8 * step) == expected
    assert hits.slots(step, start, start + 8 * step)[0].starts_at.tzinfo is start.tzinfo
    assert plan.count(start, start + 7 * step) == 3


def test_move_skips_only_the_booking_being_moved_and_respects_location() -> None:
    from app.domain.scheduling import Availability, BusyIndex

    start = datetime(2030, 1, 15, 12, 5, tzinfo=UTC)
    step = timedelta(minutes=15)
    shifts = [(2, site, (start, start + 8 * step)) for site in [1, 2]]
    external = BusyIndex([((start, start + step), 2, frozenset({1}))])
    local = [(2, 6, (start, start + step)), (2, 9, (start + step, start + 2 * step))]
    moving = Availability(shifts, local, external, moving=6)
    assert moving.offered(2, 1, start, step, start) is None
    assert moving.offered(2, None, start, step, start) == 1
    assert moving.offered(2, 2, start + step, step, start) is None
    assert moving.offered(2, 2, start + 2 * step, step, start) == 1
    assert moving.cache_day(2) is None
    assert Availability(shifts, local, external).cache_day(2) is None
    assert moving.slots(step, start, start + step) == [Slot(2, start)]
    assert moving.count(start, start + step - timedelta(microseconds=1)) == 0


def test_nearest_openings_keep_company_and_timezone_when_start_times_tie() -> None:
    from app.domain.scheduling import nearest_openings

    minsk = ZoneInfo("Europe/Minsk")
    start = datetime(2030, 1, 15, 11, 5, tzinfo=minsk)
    step = timedelta(minutes=15)
    shift = (start, start + 4 * step)
    other = (start.astimezone(UTC), shift[1].astimezone(UTC))
    busy = [(start, start + timedelta(minutes=18))]
    days = [
        (2, [60, 30], ([shift], busy)),
        (1, [30], ([other], [])),
        (2, [15], ([other], busy)),
        (3, [45], ([shift], busy)),
        (4, [], ([shift], [])),
    ]
    openings = nearest_openings(days, start)
    assert openings == {1: start, 2: start + 2 * step}
    assert openings[1].tzinfo is UTC
    assert openings[2].tzinfo is minsk
    assert nearest_openings([], start) == {}
