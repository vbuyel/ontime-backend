from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from babel.dates import format_date, format_datetime
from babel.numbers import format_decimal

from app.domain.appointment_text import appointments
from app.domain.booking import ClientData, RecordData, Slot
from app.domain.clock import MINSK
from app.domain.ports import CalendarEvent
from app.domain.workflows.nodes import conflict_data, freed_data, moment, record_data, shown

START = datetime(2032, 2, 28, 21, 5, 47, 123456, tzinfo=UTC)
VISIT = RecordData(
    15,
    START,
    START + timedelta(hours=1),
    8,
    "Алёна",
    7,
    "Маникюр 💅",
    ClientData("Ия", "+375290000000", "test@example.org"),
    START - timedelta(minutes=10),
)
SPOKEN = "EEEE, d MMMM y 'года', HH:mm"
PROMPT = "EEEE, d MMMM y 'года' (yyyy-MM-dd), HH:mm"


def test_spoken_dates_use_the_same_calendar_as_the_assistant() -> None:
    for days in range(366):
        at = datetime(2032, 1, 1, 21, 0, tzinfo=UTC) + timedelta(days=days)
        assert appointments.spoken(at) == format_datetime(at, SPOKEN, tzinfo=MINSK, locale="ru")
        assert appointments.spoken(at, include_iso=True) == format_datetime(at, PROMPT, tzinfo=MINSK, locale="ru")
        local = at.astimezone(MINSK)
        assert moment(at) == f"{format_date(local, 'd MMMM', locale='ru')} в {local:%H:%M}"


def test_prompt_treats_a_naive_clock_as_utc() -> None:
    now = datetime(2030, 12, 31, 22, 1)
    assert appointments.spoken(now, include_iso=True) == format_datetime(now, PROMPT, tzinfo=MINSK, locale="ru")


def test_slot_choices_preserve_order_offsets_duplicates_and_precise_timestamps() -> None:
    paris = ZoneInfo("Europe/Paris")
    # Two distinct instants with the same wall time in Paris.
    repeated = datetime(2030, 10, 27, 2, 15, tzinfo=paris)
    slots = [
        Slot(3, START),
        Slot(1, START.astimezone(timezone(timedelta(hours=-6)))),
        Slot(3, START),
        Slot(2, START - timedelta(minutes=10)),
        Slot(2, START.replace(tzinfo=None)),
        Slot(1, repeated),
        Slot(1, repeated.replace(fold=1)),
        Slot(3, START),
    ]
    expected = [
        {
            "staff_id": slot.staff_id,
            "starts_at": slot.starts_at.astimezone(MINSK).isoformat(),
            "when": format_datetime(slot.starts_at, SPOKEN, tzinfo=MINSK, locale="ru"),
        }
        for slot in slots
    ]
    assert appointments.slots(iter(slots)) == expected
    assert appointments.slots([]) == []


@pytest.mark.parametrize(
    "price", ["0.00", "0.01", "10.10", "999.99", "1000.00", "99999999.99", "-0.00", "1.2355", "1E+4"]
)
def test_service_prices_match_decimal_formatting(price: str) -> None:
    amount = Decimal(price)
    service = SimpleNamespace(id=32, title="Стрижка ✂", duration_min=30, price=amount)
    line = f"32: Стрижка ✂ — 30 мин, {format_decimal(amount, locale='ru')} BYN"
    assert appointments.describe(service) == line
    assert appointments.catalog([service, service]) == f"{line}\n{line}"
    assert appointments.catalog([]) == ""


def test_booking_keeps_the_utc_key_and_shows_the_local_confirmation_deadline() -> None:
    visit = replace(VISIT, starts_at=START.astimezone(MINSK))
    expected = {
        "record_id": 15,
        "starts_at": START.isoformat(),
        "client": {"name": "Ия", "phone": "+375290000000", "email": "test@example.org"},
        "record": {"date": "29 февраля", "time": "00:05", "confirm_by": "28 февраля в 23:55"},
        "service": {"title": "Маникюр 💅"},
        "master": {"name": "Алёна"},
    }
    assert record_data(visit) == expected
    confirmed = replace(visit, confirm_by=None, client=replace(visit.client, email=None))
    data = record_data(confirmed)
    assert data["client"]["email"] is None
    assert "confirm_by" not in data["record"]
    data["client"]["name"] = "Изменено"
    assert record_data(visit) == expected


def test_freed_slot_and_conflict_only_include_their_own_fields() -> None:
    event = CalendarEvent("Совещание", START - timedelta(minutes=10), START + timedelta(minutes=30))
    assert freed_data(VISIT) == {
        "slot": {"service_id": 7, "staff_id": 8, "starts_at": START.isoformat()},
        **shown(VISIT),
    }
    assert conflict_data(event, VISIT) == {
        "event": {"title": "Совещание", "date": "28 февраля", "time": "23:55–00:35"},
        "client": {"name": "Ия", "phone": "+375290000000"},
        **shown(VISIT),
    }


def test_invalid_datetime_fails_before_reading_calendar_fields() -> None:
    with pytest.raises(TypeError):
        appointments.spoken("tomorrow")
