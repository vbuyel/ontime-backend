from dataclasses import replace
from datetime import date, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import links, vault
from app.domain.booking import ClientData, RecordData
from app.domain.entities import Client, Organization, Staff, WaitlistEntry
from app.domain.errors import DomainError
from app.domain.events import EventBus, RecordCancelled
from app.domain.services.clients import ClientService
from app.domain.services.credentials import CredentialService
from app.domain.services.waitlist import WaitlistService
from app.domain.services.workflows import WorkflowService
from app.domain.workflows.engine import WorkflowEngine
from app.domain.workflows.nodes import Toolbox
from app.domain.workflows.templates import TEMPLATES
from tests.conftest import Salon
from tests.fakes import FakeLLM, FakeNotifier
from tests.test_public_booking import ANNA, IVAN, NOON, book

DAY = "2030-01-15"
GONE = ClientData("Ушедший", "+375290000001")


def freed(salon: Salon) -> RecordData:
    master, service = salon.master, salon.service
    return RecordData(5, NOON, NOON + timedelta(hours=1), master.id, master.name, service.id, service.title, GONE)


def join(client: TestClient, salon: Salon, contacts: dict[str, str], **wish: str | int | None) -> dict[str, str]:
    body = {"service_id": salon.service.id, "staff_id": None, "date": DAY, "time_from": "10:00", "time_to": "14:00"}
    response = client.post("/api/public/salon/waitlist", json=body | wish | contacts)
    return response.json() | {"status": response.status_code}


@pytest.fixture
def engine(
    session: Session, org: Organization, salon: Salon, email: FakeNotifier, telegram: FakeNotifier
) -> WorkflowEngine:
    salon.work(NOON - timedelta(hours=2), NOON + timedelta(hours=3))
    template = TEMPLATES["waitlist"]
    workflows = WorkflowService(session)
    workflows.publish(workflows.create(org, template.name, template.trigger_key, {}, template.steps))
    toolbox = Toolbox(
        salon.calendar, CredentialService(session, vault, {}), email, telegram, links, FakeLLM(), EventBus()
    )
    return WorkflowEngine(session, toolbox)


def test_a_freed_time_reaches_every_match_and_only_the_first_books_it(
    client: TestClient,
    session: Session,
    org: Organization,
    salon: Salon,
    engine: WorkflowEngine,
    email: FakeNotifier,
    telegram: FakeNotifier,
) -> None:
    other = Staff(organization_id=org.id, name="Мария", services=[salon.service])
    session.add(other)
    session.flush()
    assert join(client, salon, ANNA)["telegram_link"] is None  # no shared bot in tests
    assert join(client, salon, IVAN, staff_id=salon.master.id)["status"] == 201
    join(client, salon, IVAN | {"phone": "+375291110000"}, time_from="15:00", time_to="18:00")  # another time
    join(client, salon, IVAN | {"phone": "+375291110001"}, staff_id=other.id)  # another master
    session.execute(update(Client).filter_by(phone=ANNA["phone"]).values(telegram_chat_id=77))

    engine.on_event(RecordCancelled(org.id, freed(salon)))

    service, staff = salon.service.id, salon.master.id
    link = f"http://localhost:8080/b/salon?service={service}&staff={staff}&date=2030-01-15&time=12%3A00"
    [(to_anna, telegram_message)] = telegram.sent
    assert to_anna.telegram_chat_id == 77
    assert telegram_message.text == f"Освободилось время: Стрижка, 15 января в 12:00. Успейте записаться: {link}"
    [(to_ivan, letter)] = email.sent
    assert (to_ivan.email, letter.subject, letter.text) == (
        IVAN["email"],
        "Освободилось время в «Салон»",
        telegram_message.text,
    )

    assert book(client, salon, NOON)["status"] == 201
    assert book(client, salon, NOON, **IVAN) == {
        "detail": "Это время уже заняли, выберите другое",
        "status": 409,
    }


def test_booking_closes_the_clients_entries_for_that_day(session: Session, org: Organization, salon: Salon) -> None:
    waitlist = WaitlistService(session, ClientService(session))
    today, service = date(2030, 1, 1), salon.service.id
    for contacts in (ANNA, IVAN):
        waitlist.join(org.id, service, None, date(2030, 1, 15), time(10), time(14), ClientData(**contacts), today)
    waitlist.close_for(org.id, replace(freed(salon), client=ClientData(**ANNA)))
    matches = waitlist.matches(org.id, service, salon.master.id, NOON)
    assert [entry.client.phone for entry in matches] == [IVAN["phone"]]

    waitlist.close_past(date(2030, 1, 16))
    assert session.scalars(select(WaitlistEntry).filter_by(closed_at=None)).all() == []


def test_join_refuses_a_bad_window(session: Session, org: Organization, salon: Salon) -> None:
    waitlist = WaitlistService(session, ClientService(session))
    anna, service = ClientData(**ANNA), salon.service.id
    with pytest.raises(DomainError, match="раньше"):
        waitlist.join(org.id, service, None, date(2030, 1, 15), time(14), time(10), anna, date(2030, 1, 1))
    with pytest.raises(DomainError, match="прошла"):
        waitlist.join(org.id, service, None, date(2030, 1, 15), time(10), time(14), anna, date(2030, 1, 16))
