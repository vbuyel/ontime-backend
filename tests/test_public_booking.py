from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import ExclusionViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.entities import Client, Organization, Record
from app.domain.ports import CalendarEvent
from tests.conftest import Salon

NOON = datetime(2030, 1, 15, 9, tzinfo=UTC)  # 12:00 in Minsk
ANNA = {"name": "Анна", "phone": "+375291112233", "email": "anna@example.by"}
IVAN = {"name": "Иван", "phone": "+375295556677", "email": "ivan@example.by"}


@pytest.fixture
def salon(salon: Salon) -> Salon:
    salon.work(NOON - timedelta(hours=2), NOON + timedelta(hours=3))  # 10:00–15:00
    return salon


def book(client: TestClient, salon: Salon, starts_at: datetime, **contacts: str) -> dict[str, str]:
    body = {"service_id": salon.service.id, "staff_id": salon.master.id, "starts_at": starts_at.isoformat()}
    response = client.post("/api/public/salon/bookings", json=body | (contacts or ANNA))
    return response.json() | {"status": response.status_code}


def starts(client: TestClient, salon: Salon) -> list[str]:
    query = {"service_id": salon.service.id, "day": "2030-01-15"}
    return [slot["starts_at"][11:16] for slot in client.get("/api/public/salon/slots", params=query).json()]


def test_free_time_is_working_hours_minus_busy_time_in_google(client: TestClient, salon: Salon) -> None:
    assert starts(client, salon)[:3] == ["07:00", "07:15", "07:30"]  # UTC: 10:00 in Minsk
    assert starts(client, salon)[-1] == "11:00"  # the last hour that ends by 15:00
    calendar_id = salon.master.calendar.google_calendar_id
    salon.calendar.edit(calendar_id, "dentist", CalendarEvent("Стоматолог", NOON, NOON + timedelta(hours=1)))
    assert "08:15" not in starts(client, salon) and "09:30" not in starts(client, salon)
    assert "08:00" in starts(client, salon) and "10:00" in starts(client, salon)


def test_book_move_and_cancel_show_in_google(
    client: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    assert client.get("/api/public/salon").json()["services"][0]["title"] == "Стрижка"

    token = book(client, salon, NOON)["token"]
    record = session.scalars(select(Record)).one()
    assert salon.records == {
        record.event_id: CalendarEvent("Заявка · Стрижка: Анна", NOON, NOON + timedelta(hours=1), ANNA["phone"])
    }
    assert session.scalar(select(Client.name).filter_by(organization_id=org.id, phone=ANNA["phone"])) == "Анна"
    booking = client.get(f"/api/public/bookings/{token}").json()
    assert (booking["service"], booking["staff"], booking["slug"]) == ("Стрижка", "Оксана", "salon")

    later = NOON + timedelta(minutes=30)  # overlaps the record's own time
    assert client.post(f"/api/public/bookings/{token}/move", json={"starts_at": later.isoformat()}).status_code == 200
    assert salon.records[record.event_id].starts_at == record.starts_at == later

    assert client.post(f"/api/public/bookings/{token}/cancel").status_code == 204
    assert salon.records == {}
    assert session.scalars(select(Record)).all() == []
    assert client.get(f"/api/public/bookings/{token}").json() == {"detail": "Запись отменена"}


def test_a_taken_time_is_refused(client: TestClient, session: Session, salon: Salon) -> None:
    taken = {"detail": "Это время уже заняли, выберите другое", "status": 409}
    assert book(client, salon, NOON)["status"] == 201
    assert book(client, salon, NOON, **IVAN) == taken
    assert book(client, salon, NOON + timedelta(minutes=30), **IVAN) == taken  # overlaps
    assert book(client, salon, NOON + timedelta(hours=5), **IVAN) == taken  # after working hours
    assert book(client, salon, NOON + timedelta(hours=1, minutes=17), **IVAN) == taken  # never offered


def test_the_database_refuses_a_second_record_over_the_same_time(
    client: TestClient, session: Session, salon: Salon
) -> None:
    """Two clients book at once: both saw the time free, the database lets only the first one through."""
    other = Client(organization_id=salon.master.organization_id, phone=IVAN["phone"], name="Иван")
    first = Record(
        staff=salon.master, service=salon.service, client=other, starts_at=NOON, ends_at=NOON + timedelta(hours=1)
    )
    session.add(first)
    session.flush()  # in the database, not yet in Google
    assert book(client, salon, NOON + timedelta(minutes=30))["status"] == 409
    assert list(salon.records) == []

    second = Record(
        staff=salon.master, service=salon.service, client=other, starts_at=NOON, ends_at=NOON + timedelta(minutes=15)
    )
    with pytest.raises(IntegrityError) as error, session.begin_nested():
        session.add(second)
        session.flush()
    assert isinstance(error.value.orig, ExclusionViolation)


def test_a_tampered_token_is_not_found(client: TestClient, session: Session, salon: Salon) -> None:
    token = book(client, salon, NOON)["token"]
    tampered = token[:-2] + ("A" if token[-2] != "A" else "B") + token[-1]
    for forged in (tampered, "garbage"):
        assert client.get(f"/api/public/bookings/{forged}").status_code == 404
        assert client.post(f"/api/public/bookings/{forged}/cancel").status_code == 404
    assert len(session.scalars(select(Record)).all()) == 1


def test_the_marketing_checkbox_records_consent(client: TestClient, session: Session, salon: Salon) -> None:
    body = {"service_id": salon.service.id, "staff_id": salon.master.id} | ANNA
    for hour, marketing in ((0, False), (2, True)):
        starts_at = (NOON + timedelta(hours=hour)).isoformat()
        client.post("/api/public/salon/bookings", json=body | {"starts_at": starts_at, "marketing": marketing})
        consent = session.scalar(select(Client.marketing_consent_at).filter_by(phone=ANNA["phone"]))
        assert (consent is not None) == marketing
