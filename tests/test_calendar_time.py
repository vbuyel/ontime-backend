from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest

from app.adapters.dev_google import HOURS_PREFIX, DevCalendar
from app.domain import dates
from app.domain.clock import MINSK
from app.domain.errors import Unprocessable
from app.domain.ports import CalendarEvent
from app.domain.scheduling import _bounds, _ticks, free_slots
from app.domain.services.analytics import DateRange, period_days, report_range

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
TICK = timedelta(microseconds=1)
WARSAW = ZoneInfo("Europe/Warsaw")


@pytest.mark.parametrize(
    "moment",
    [
        EPOCH,
        EPOCH - TICK,
        datetime.min.replace(tzinfo=timezone(timedelta(hours=14))),
        datetime.max.replace(tzinfo=timezone(timedelta(hours=-12))),
        datetime(1900, 3, 1, tzinfo=UTC),
        datetime(2000, 2, 29, 23, 55, 59, 999999, tzinfo=ZoneInfo("Asia/Kathmandu")),
        datetime(2026, 12, 31, 22, tzinfo=timezone(-timedelta(seconds=30, microseconds=2))),
        datetime(2030, 10, 27, 2, 30, tzinfo=WARSAW, fold=0),
        datetime(2030, 10, 27, 2, 30, tzinfo=WARSAW, fold=1),
    ],
)
def test_timestamp_matches_integer_datetime_arithmetic(moment: datetime) -> None:
    expected = (moment - EPOCH) // TICK
    assert _ticks(moment) == expected
    assert _bounds((moment, EPOCH)) == (expected, 0)
    assert dates.intervals(iter([(moment, EPOCH), (EPOCH, moment)])) == [(expected, 0), (0, expected)]


def test_rejects_missing_timezone_instead_of_using_server_time() -> None:
    class NoOffset(tzinfo):
        def utcoffset(self, dt: datetime | None) -> None:
            return None

    for value in (datetime(2030, 1, 1), EPOCH.replace(tzinfo=NoOffset())):
        with pytest.raises(TypeError):
            _ticks(value)
        with pytest.raises(TypeError):
            dates.intervals([(EPOCH, value)])
    with pytest.raises(ValueError):
        dates.bounds((EPOCH,))


def test_pre_epoch_slots_do_not_round_into_the_next_day() -> None:
    first = EPOCH - TICK
    slots = free_slots([(5, [(first, first + timedelta(minutes=30))], [])], timedelta(minutes=15), first)
    assert [s.starts_at for s in slots] == [first, first + timedelta(minutes=15)]


@pytest.mark.parametrize("month, day, hours", [(3, 31, 23), (10, 27, 25)])
def test_local_days_and_slots_across_offset_changes(month: int, day: int, hours: int) -> None:
    start, end = dates.day_window(date(2030, month, day), WARSAW)
    assert start.hour == end.hour == 0
    assert _ticks(end) - _ticks(start) == hours * 3600 * 1_000_000
    assert dates.day_window(start.date(), WARSAW, days=2)[1] == end + timedelta(days=1)
    slots = free_slots([(1, [(start, end)], [])], timedelta(minutes=15), start)
    assert len(slots) == 4 * hours
    assert [s.starts_at.astimezone(UTC) for s in slots] == [
        start.astimezone(UTC) + timedelta(minutes=15 * i) for i in range(4 * hours)
    ]
    assert [s.starts_at.fold for s in slots if s.starts_at.hour == 2] == ([] if hours == 23 else [0] * 4 + [1] * 4)


@pytest.mark.parametrize(
    "kind, now, first, after, previous",
    [
        ("day", "2024-02-28T21:00:00+00:00", "2024-02-29", "2024-03-01", "2024-02-28"),
        ("week", "2025-01-05T20:59:59+00:00", "2024-12-30", "2025-01-06", "2024-12-23"),
        ("week", "2025-01-05T21:00:00+00:00", "2025-01-06", "2025-01-13", "2024-12-30"),
        ("month", "2024-12-31T21:00:00+00:00", "2025-01-01", "2025-02-01", "2024-12-01"),
        ("month", "2100-02-28T20:00:00+00:00", "2100-02-01", "2100-03-01", "2100-01-01"),
    ],
)
def test_local_report_boundaries(kind: str, now: str, first: str, after: str, previous: str) -> None:
    current = datetime.fromisoformat(now)
    assert period_days(kind, current.astimezone(MINSK).date()) == (date.fromisoformat(first), date.fromisoformat(after))
    expected = [datetime.fromisoformat(value).replace(tzinfo=MINSK) for value in (first, after, previous)]
    assert report_range(kind, current) == DateRange(*expected)


def test_custom_report_keeps_local_day_arithmetic_and_fractional_seconds() -> None:
    start = datetime(2010, 3, 27, 12, 0, 0, 1, tzinfo=MINSK)
    end = datetime(2010, 3, 29, 12, 0, 0, 2, tzinfo=MINSK)
    assert start.utcoffset() != end.utcoffset()
    result = report_range("day", EPOCH, start.astimezone(UTC), end)
    assert result == DateRange(start, end, start - (end - start))
    assert result.start.tzinfo is MINSK and result.previous_start.tzinfo is MINSK
    assert report_range("month", EPOCH, EPOCH, EPOCH + 366 * timedelta(days=1)).previous_start == (
        EPOCH - 366 * timedelta(days=1)
    ).astimezone(MINSK)


@pytest.mark.parametrize(
    "start, end",
    [
        (None, EPOCH),
        (EPOCH, None),
        (EPOCH, EPOCH),
        (EPOCH, EPOCH - TICK),
        (EPOCH, EPOCH + timedelta(days=366) + TICK),
        (datetime.min.replace(tzinfo=MINSK), datetime.min.replace(tzinfo=MINSK) + TICK),
    ],
)
def test_invalid_ranges_keep_the_domain_error(start: datetime | None, end: datetime | None) -> None:
    with pytest.raises(Unprocessable):
        report_range("week", EPOCH, start, end)


def test_daily_hours_clipping_and_calendar_isolation() -> None:
    start = datetime(2030, 4, 1, 8, 30, tzinfo=UTC)
    end = start + timedelta(days=1)
    client = DevCalendar()
    client.put("t", "taken", "a", CalendarEvent("busy", start, end))
    left, right = HOURS_PREFIX + "a", HOURS_PREFIX + "b"
    result = client.busy("t", [left, "taken", right], start, end)
    assert (
        result[left]
        == result[right]
        == [
            (start, datetime(2030, 4, 1, 20, tzinfo=MINSK)),
            (datetime(2030, 4, 2, 10, tzinfo=MINSK), end),
        ]
    )
    assert result[left][0][0].tzinfo is UTC and result[right][-1][1].tzinfo is UTC
    assert result["taken"] == [(start, end)]
    result[left].clear()
    assert len(result[right]) == 2
    assert client.busy("t", [left], result[right][0][1], result[right][1][0]) == {left: []}


def test_daily_hours_do_not_drift_across_dst() -> None:
    start = datetime(2030, 3, 30, tzinfo=WARSAW)
    hours = dates.daily_hours(start, start + timedelta(days=2), WARSAW, time(10), time(20))
    assert [a.hour for a, _ in hours] == [10, 10]
    assert hours[1][0].astimezone(UTC) - hours[0][0].astimezone(UTC) == timedelta(hours=23)


def test_day_window_rejects_bad_lengths_and_calendar_overflow() -> None:
    with pytest.raises(ValueError):
        dates.day_window(EPOCH.date(), MINSK, days=0)
    with pytest.raises(OverflowError):
        dates.day_window(date.max, MINSK)
    with pytest.raises(OverflowError):
        dates.day_window(EPOCH.date(), MINSK, days=2**31 - 1)


def test_periods_at_calendar_limits_do_not_wrap_around() -> None:
    assert period_days("month", date.min) == (date.min, date(1, 2, 1))
    with pytest.raises(Unprocessable):
        report_range("month", datetime.min.replace(tzinfo=MINSK))
    with pytest.raises(Unprocessable):
        report_range("week", datetime.max.replace(tzinfo=MINSK))
