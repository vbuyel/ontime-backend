from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_org, get_booking, get_bus, links
from app.api.routers import telegram
from app.config import settings
from app.domain.entities import Organization, Record, User
from app.domain.events import EventBus, RecordConfirmed, RecordDeclined
from app.domain.workflows.actions import RequestConfirmation, Text
from app.domain.workflows.nodes import RunContext, Skip, Toolbox
from app.main import app
from tests.conftest import Salon
from tests.fakes import FakeLLM, FakeNotifier

NOON = datetime(2030, 1, 15, 9, tzinfo=UTC)  # 12:00 in Minsk
ANNA = {"name": "Анна", "phone": "+375291112233"}
OWNER_CHAT = 77


@pytest.fixture
def events(salon: Salon) -> list[object]:
    """What the booking service publishes about decisions."""
    published: list[object] = []
    bus = EventBus()
    for event_type in (RecordConfirmed, RecordDeclined):
        bus.subscribe(event_type, published.append)
    app.dependency_overrides[get_bus] = lambda: bus
    salon.work(NOON - timedelta(hours=2), NOON + timedelta(hours=3))
    return published


def book(client: TestClient, salon: Salon) -> int:
    body = {"service_id": salon.service.id, "staff_id": salon.master.id, "starts_at": NOON.isoformat()} | ANNA
    return client.post("/api/public/salon/bookings", json=body).status_code


def the_record(session: Session) -> Record:
    return session.scalars(select(Record)).one()


def test_a_new_record_holds_its_time_until_the_owner_confirms_it(
    owner: TestClient, session: Session, salon: Salon, events: list[object]
) -> None:
    assert book(owner, salon) == 201
    record = the_record(session)
    assert record.confirm_by == record.created_at + (NOON - record.created_at) * 0.9
    assert salon.records[record.event_id].title == "Заявка · Стрижка: Анна"
    assert book(owner, salon) == 409  # the time stays taken while the owner decides

    [pending] = owner.get("/api/records/pending").json()
    assert (pending["id"], pending["client_name"], pending["service"]) == (record.id, "Анна", "Стрижка")
    assert owner.post(f"/api/records/{record.id}/confirm").status_code == 204
    assert salon.records[record.event_id].title == "Стрижка: Анна"
    assert owner.get("/api/records/pending").json() == []
    assert [type(event) for event in events] == [RecordConfirmed]

    again = owner.post(f"/api/records/{record.id}/confirm")
    assert (again.status_code, again.json()["detail"]) == (409, "Запись уже подтверждена")


def test_the_client_sees_whether_the_record_is_confirmed(
    owner: TestClient, session: Session, salon: Salon, events: list[object]
) -> None:
    book(owner, salon)
    record = the_record(session)
    token = links.record_token(record.staff.organization_id, record.id)
    assert owner.get(f"/api/public/bookings/{token}").json()["confirm_by"] is not None
    owner.post(f"/api/records/{record.id}/confirm")
    assert owner.get(f"/api/public/bookings/{token}").json()["confirm_by"] is None


def test_a_declined_record_frees_its_time(
    owner: TestClient, session: Session, salon: Salon, events: list[object]
) -> None:
    book(owner, salon)
    assert owner.post(f"/api/records/{the_record(session).id}/decline").status_code == 204
    assert session.scalars(select(Record)).all() == [] and salon.records == {}
    [declined] = events
    assert isinstance(declined, RecordDeclined) and not declined.expired
    assert book(owner, salon) == 201


def test_a_record_not_confirmed_in_time_declines_itself(
    client: TestClient, session: Session, salon: Salon, events: list[object]
) -> None:
    book(client, salon)
    record = the_record(session)
    bookings = get_booking(session, salon.sync, app.dependency_overrides[get_bus]())
    bookings.expire(record.confirm_by - timedelta(seconds=1))
    assert session.scalars(select(Record)).all() == [record]

    bookings.expire(record.confirm_by)
    assert session.scalars(select(Record)).all() == [] and salon.records == {}
    [declined] = events
    assert isinstance(declined, RecordDeclined) and declined.expired


def test_an_organization_decides_only_its_own_records(
    owner: TestClient, session: Session, salon: Salon, events: list[object]
) -> None:
    book(owner, salon)
    user = User(email="other@ontime.by", password_hash="x", first_name="В", last_name="Г")
    stranger = Organization(owner=user, name="Другой", slug="other", unp="190000002")
    session.add(stranger)
    session.flush()
    app.dependency_overrides[current_org] = lambda: stranger
    assert owner.post(f"/api/records/{the_record(session).id}/confirm").status_code == 404
    assert owner.get("/api/records/pending").json() == []


def test_the_owner_decides_from_telegram(
    client: TestClient,
    session: Session,
    org: Organization,
    salon: Salon,
    events: list[object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "telegram_webhook_secret", "s3cret")
    monkeypatch.setattr(telegram, "shared_bot_id", "42")
    org.owner_telegram_chat_id = OWNER_CHAT
    book(client, salon)
    record = the_record(session)

    def press(data: str, chat_id: int = OWNER_CHAT) -> str:
        update = {"update_id": 1, "callback_query": {"id": "q", "from": {"id": chat_id}, "data": data}}
        headers = {"X-Telegram-Bot-Api-Secret-Token": "s3cret"}
        return client.post("/api/telegram/42", json=update, headers=headers).json()["text"]

    assert press(f"confirm:{record.id}", chat_id=99) == "Подтверждать заявки может только владелец"
    assert record.confirmed_at is None
    assert press(f"confirm:{record.id}") == "Запись подтверждена"
    assert press(f"decline:{record.id}") == "Запись уже подтверждена"
    assert press("decline:999999") == "Заявка уже закрыта: клиент отменил её или истёк срок подтверждения"


def test_the_request_goes_to_the_owners_telegram_with_buttons_or_by_email(
    client: TestClient, session: Session, org: Organization, salon: Salon, events: list[object]
) -> None:
    email, bot = FakeNotifier(), FakeNotifier()
    toolbox = Toolbox(salon.calendar, salon.sync.credentials, email, bot, links, FakeLLM(), EventBus())
    not_pending = "Работает только с новой записью, которая ждёт подтверждения"

    def run(record_id: int | None) -> object:
        ctx = RunContext(session, org, {"record_id": record_id}, datetime.now(UTC), toolbox)
        return RequestConfirmation().run(ctx, Text(text="Новая заявка"))

    assert run(None) == Skip(not_pending)
    book(client, salon)
    record = the_record(session)

    assert run(record.id) == {}
    [(to, letter)] = email.sent
    assert (to.email, letter.text) == (
        org.owner.email,
        f"Новая заявка\n\nПодтвердить или отклонить: {links.requests()}",
    )

    org.owner_telegram_chat_id = OWNER_CHAT
    run(record.id)
    [(to, message)] = bot.sent
    assert to.telegram_chat_id == OWNER_CHAT
    assert message.buttons == [("Подтвердить", f"confirm:{record.id}"), ("Отклонить", f"decline:{record.id}")]

    record.confirmed_at = datetime.now(UTC)
    assert run(record.id) == Skip(not_pending)
