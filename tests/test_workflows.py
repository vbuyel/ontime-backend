from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jinja2.exceptions import SecurityError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_bus, links, vault
from app.domain.booking import ClientData, RecordData
from app.domain.entities import Client, Credential, Organization, Record, WorkflowRun
from app.domain.events import EventBus, RecordCancelled, RecordChanged, RecordConfirmed, RecordCreated, Tick
from app.domain.ports import Message, Recipient, SenderCredential
from app.domain.services.credentials import CredentialService
from app.domain.services.workflows import WorkflowService
from app.domain.workflows.engine import WorkflowEngine
from app.domain.workflows.nodes import Toolbox, templates
from app.domain.workflows.templates import TEMPLATES
from app.main import app
from tests.conftest import Salon
from tests.fakes import FakeCalendar, FakeLLM, FakeNotifier

START = datetime(2030, 1, 15, 9, tzinfo=UTC)  # 12:00 in Minsk
CHAT = 555
IVAN = ClientData("Иван", "+375291112233", "ivan@example.by")


def record(record_id: int = 7, start: datetime = START, client: ClientData = IVAN) -> RecordData:
    return RecordData(record_id, start, start + timedelta(hours=1), 9, "Оксана", 1, "Стрижка", client)


def telegram_step(text: str) -> dict[str, Any]:
    return {"key": "send_telegram", "params": {"text": text}}


def make_engine(session: Session, email: FakeNotifier, telegram: FakeNotifier) -> WorkflowEngine:
    credentials = CredentialService(session, vault, {})
    return WorkflowEngine(session, Toolbox(FakeCalendar(), credentials, email, telegram, links, FakeLLM(), EventBus()))


@pytest.fixture
def engine(session: Session, org: Organization, email: FakeNotifier, telegram: FakeNotifier) -> WorkflowEngine:
    session.add(Client(organization_id=org.id, phone=IVAN.phone, name=IVAN.name, telegram_chat_id=CHAT))
    session.flush()
    return make_engine(session, email, telegram)


def publish(session: Session, org: Organization, trigger: str, steps: list[Any], **params: Any) -> int:
    workflows = WorkflowService(session)
    workflow = workflows.create(org, "Сценарий", trigger, params, steps)
    workflows.publish(workflow)
    return workflow.id


def runs(session: Session) -> list[WorkflowRun]:
    return list(session.scalars(select(WorkflowRun).order_by(WorkflowRun.id)))


def texts(notifier: FakeNotifier) -> list[str]:
    return [message.text for _, message in notifier.sent]


def test_an_event_starts_a_run_and_logs_every_step(
    session: Session, org: Organization, engine: WorkflowEngine, email: FakeNotifier, telegram: FakeNotifier
) -> None:
    text = "Вы записаны: {{service.title}}, {{master.name}}, {{record.date}} в {{record.time}}. {{cancel_link}}"
    letter = {"key": "send_email", "params": {"subject": "Запись в «{{org.name}}»", "text": text}}
    publish(session, org, "record_created", [telegram_step(text), letter])

    engine.on_event(RecordCreated(org.id, record()))

    [run] = runs(session)
    assert run.status == "success"
    assert [(step.step_path, step.status) for step in run.steps] == [("0", "success"), ("1", "success")]
    [(recipient, message)] = telegram.sent
    assert recipient == Recipient(telegram_chat_id=CHAT)
    assert message.text.startswith("Вы записаны: Стрижка, Оксана, 15 января в 12:00. http://localhost:8080/c/")
    assert email.sent == [
        (Recipient(email=IVAN.email), Message("Запись в «Салон»", message.text, reply_to=org.owner.email))
    ]
    assert telegram.senders == email.senders == [None]  # no own bot or mail server: OnTime's shared ones


def test_condition_takes_the_branch_only_when_it_holds(
    session: Session, org: Organization, engine: WorkflowEngine, telegram: FakeNotifier
) -> None:
    check = {"field": "client.email", "operator": "filled"}
    publish(
        session,
        org,
        "record_created",
        [{"key": "if", "params": check, "then": [telegram_step("есть email")]}, telegram_step("нет email")],
    )
    engine.on_event(RecordCreated(org.id, record(1)))
    engine.on_event(RecordCreated(org.id, record(2, client=ClientData(IVAN.name, IVAN.phone))))
    assert texts(telegram) == ["есть email", "нет email"]
    assert [[step.step_path for step in run.steps] for run in runs(session)] == [["0", "0.then.0"], ["0", "1"]]


def test_delay_waits_and_resumes_on_tick(
    session: Session, org: Organization, engine: WorkflowEngine, telegram: FakeNotifier
) -> None:
    publish(session, org, "record_created", [{"key": "delay", "params": {"amount": 1}}, telegram_step("Прошёл час")])
    engine.on_event(RecordCreated(org.id, record()))
    [run] = runs(session)
    assert run.status == "waiting"

    now = datetime.now(UTC)
    engine.on_event(Tick(now + timedelta(minutes=30)))
    assert run.status == "waiting"
    engine.on_event(Tick(now + timedelta(minutes=61)))
    assert run.status == "success"
    assert texts(telegram) == ["Прошёл час"]


def stored(session: Session, salon: Salon, start: datetime = START) -> Record:
    client = session.scalars(select(Client).filter_by(phone=IVAN.phone)).one()
    row = Record(
        staff=salon.master,
        service=salon.service,
        client=client,
        starts_at=start,
        ends_at=start + timedelta(hours=1),
        confirmed_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()
    return row


@pytest.mark.parametrize(
    ("change", "status", "sent"),
    [("none", "success", ["Завтра в 12:00"]), ("moved", "skipped", []), ("deleted", "skipped", [])],
)
def test_a_reminder_is_rechecked_before_it_is_sent(
    session: Session,
    org: Organization,
    engine: WorkflowEngine,
    salon: Salon,
    telegram: FakeNotifier,
    change: str,
    status: str,
    sent: list[str],
) -> None:
    publish(session, org, "before_visit", [telegram_step("Завтра в {{record.time}}")], hours=24)
    row = stored(session, salon)
    engine.on_event(RecordCreated(org.id, row.data()))  # reminders wait for the owner's confirmation
    assert runs(session) == []
    engine.on_event(RecordConfirmed(org.id, row.data()))
    [run] = runs(session)
    assert (run.status, run.resume_at) == ("waiting", START - timedelta(hours=24))

    if change == "moved":  # the event about the change was lost
        row.starts_at, row.ends_at = START + timedelta(hours=1), START + timedelta(hours=2)
    elif change == "deleted":
        session.delete(row)
    session.flush()
    engine.on_event(Tick(START - timedelta(hours=23)))
    assert run.status == status
    assert texts(telegram) == sent


def test_moving_a_record_reschedules_its_reminder_and_cancelling_drops_it(
    session: Session, org: Organization, engine: WorkflowEngine
) -> None:
    publish(session, org, "before_visit", [telegram_step("Скоро визит")], hours=2)
    moved = record(start=START + timedelta(days=1))
    engine.on_event(RecordConfirmed(org.id, record()))
    engine.on_event(RecordChanged(org.id, record()))  # a change that kept the time: nothing new
    engine.on_event(RecordChanged(org.id, moved))
    assert [(run.status, run.resume_at) for run in runs(session)] == [
        ("skipped", None),
        ("waiting", moved.starts_at - timedelta(hours=2)),
    ]
    engine.on_event(RecordChanged(org.id, record()))  # moved back: the old time gets a run again
    engine.on_event(RecordCancelled(org.id, record()))
    assert [run.status for run in runs(session)] == ["skipped", "skipped", "skipped"]


def test_dedupe_key_prevents_a_double_run(
    session: Session, org: Organization, engine: WorkflowEngine, telegram: FakeNotifier
) -> None:
    publish(session, org, "record_created", [telegram_step("Вы записаны")])
    engine.on_event(RecordCreated(org.id, record()))
    engine.on_event(RecordCreated(org.id, record()))  # the same event twice
    assert len(runs(session)) == 1
    assert texts(telegram) == ["Вы записаны"]


class FlakyNotifier(FakeNotifier):
    """Fails on the first message."""

    def send(self, sender: SenderCredential | None, recipient: Recipient, message: Message) -> None:
        if not hasattr(self, "failed"):
            self.failed = True
            raise OSError("network down")
        super().send(sender, recipient, message)


def test_a_failed_step_is_retried_as_attempt_2(session: Session, org: Organization, engine: WorkflowEngine) -> None:
    flaky = FlakyNotifier()
    engine.toolbox = replace(engine.toolbox, telegram=flaky)
    publish(session, org, "record_created", [{"key": "delay", "params": {"amount": 1}}, telegram_step("Привет")])
    engine.on_event(RecordCreated(org.id, record()))
    engine.on_event(Tick(datetime.now(UTC) + timedelta(hours=2)))
    [run] = runs(session)
    assert (run.status, run.steps[-1].error) == ("failed", "Не удалось выполнить шаг, попробуйте повторить")

    engine.retry(run)
    assert run.status == "success"
    assert [(step.step_path, step.attempt, step.status) for step in run.steps] == [
        ("0", 1, "success"),
        ("1", 1, "failed"),
        ("1", 2, "success"),
    ]
    assert texts(flaky) == ["Привет"]


def test_the_sandbox_rejects_internals(
    session: Session, org: Organization, engine: WorkflowEngine, telegram: FakeNotifier
) -> None:
    with pytest.raises(SecurityError):
        templates.from_string("{{ ''.__class__ }}").render()
    publish(session, org, "record_created", [telegram_step("{{ ''.__class__.__mro__ }}")])
    engine.on_event(RecordCreated(org.id, record()))
    [run] = runs(session)
    assert (run.status, run.steps[0].error) == (
        "failed",
        "Ошибка в тексте сообщения: проверьте переменные в фигурных скобках",
    )
    assert texts(telegram) == []


def test_a_draft_edit_does_not_change_the_published_behaviour(
    session: Session, org: Organization, engine: WorkflowEngine, telegram: FakeNotifier
) -> None:
    workflows = WorkflowService(session)
    workflow = workflows.get(org, publish(session, org, "record_created", [telegram_step("Версия 1")]))
    workflows.save(workflow, workflow.name, "record_created", {}, [telegram_step("Версия 2")])
    assert workflow.latest.id != workflow.published_version_id
    engine.on_event(RecordCreated(org.id, record(1)))

    workflows.publish(workflow)
    engine.on_event(RecordCreated(org.id, record(2)))
    assert texts(telegram) == ["Версия 1", "Версия 2"]


def test_a_booking_fires_the_templates(
    owner: TestClient, session: Session, org: Organization, salon: Salon, email: FakeNotifier, telegram: FakeNotifier
) -> None:
    """Acceptance: the installed templates tell the client the request is awaiting confirmation (from the business's
    own bot and by email), ask the owner to confirm it, and schedule the reminders once the owner does."""
    WorkflowService(session).install_templates(org)
    bot = {"token": "777:x", "webhook_secret": "w"}
    session.add(Credential(organization_id=org.id, kind="telegram_bot", external_id="777", secret=vault.seal(bot)))
    session.add(Client(organization_id=org.id, phone=IVAN.phone, name="Иван", telegram_chat_id=CHAT))
    session.flush()
    salon.work(START - timedelta(hours=2), START + timedelta(hours=6))
    bus = EventBus()
    for event_type in (RecordCreated, RecordConfirmed):
        bus.subscribe(event_type, make_engine(session, email, telegram).on_event)
    app.dependency_overrides[get_bus] = lambda: bus

    body = {"service_id": salon.service.id, "staff_id": salon.master.id, "starts_at": START.isoformat()}
    contacts = {"name": IVAN.name, "phone": IVAN.phone, "email": IVAN.email}
    assert owner.post("/api/public/salon/bookings", json=body | contacts).status_code == 201

    assert texts(telegram)[0].startswith("Заявка принята: Стрижка, Оксана, 15 января в 12:00. «Салон» подтвердит")
    assert telegram.senders == [bot]
    (recipient, letter), (to_owner, request) = email.sent
    assert (recipient.email, letter.text, letter.reply_to) == (IVAN.email, texts(telegram)[0], org.owner.email)
    assert to_owner.email == org.owner.email  # the owner has not linked Telegram
    assert request.text.startswith("Новая заявка: Стрижка, Оксана, 15 января в 12:00. Клиент: Иван, +375291112233.")
    assert request.text.endswith("Подтвердить или отклонить: http://localhost:8080/app/requests")
    assert letter.subject == "Ваша запись в «Салон»"
    [pending] = owner.get("/api/records/pending").json()
    assert owner.post(f"/api/records/{pending['id']}/confirm").status_code == 204
    assert texts(telegram)[1].startswith("Запись подтверждена: Стрижка, Оксана, 15 января в 12:00.")
    executions = {run["workflow"]["name"]: run for run in owner.get("/api/executions").json()}
    assert executions["Новая запись"]["status"] == "success"
    assert executions["Подтверждение записи"]["status"] == "success"
    assert executions["Напоминание за 24 ч"]["resume_at"] == "2030-01-14T09:00:00Z"
    assert executions["Напоминание за 2 ч"]["resume_at"] == "2030-01-15T07:00:00Z"
    unpublished = {w["name"] for w in owner.get("/api/workflows").json() if not w["published_version_id"]}
    assert unpublished == {"Возвращение"}  # marketing waits for the owner
    assert {"record_created", "before_visit", "if", "delay"} <= {n["key"] for n in owner.get("/api/nodes").json()}


ELEVEN = datetime(2030, 3, 1, 8, tzinfo=UTC)  # Friday, 11:00 in Minsk
LONG_AGO, LATELY = ELEVEN - timedelta(days=90), ELEVEN - timedelta(days=9)


def subscriber(session: Session, org: Organization, n: int, **fields: Any) -> Client:
    phone = f"+37529000000{n}"
    client = Client(organization_id=org.id, phone=phone, name=f"Клиент {n}", email=f"{n}@example.by", **fields)
    session.add(client)
    session.flush()
    return client


def test_inactive_consenting_clients_get_one_win_back_with_the_unsubscribe_link(
    session: Session,
    org: Organization,
    engine: WorkflowEngine,
    salon: Salon,
    email: FakeNotifier,
    telegram: FakeNotifier,
) -> None:
    """Acceptance: only consenting, subscribed clients inactive for N days get one message."""
    consenting = subscriber(session, org, 1, marketing_consent_at=ELEVEN, telegram_chat_id=1)
    unsubscribed = subscriber(session, org, 2, marketing_consent_at=ELEVEN, unsubscribed_at=ELEVEN, telegram_chat_id=2)
    silent = subscriber(session, org, 3, telegram_chat_id=3)
    recent = subscriber(session, org, 4, marketing_consent_at=ELEVEN, telegram_chat_id=4)
    subscriber(session, org, 5, marketing_consent_at=ELEVEN, telegram_chat_id=5)  # never visited
    visits = [(consenting, LONG_AGO), (unsubscribed, LONG_AGO), (silent, LONG_AGO), (recent, LATELY)]
    for hour, (client, visit) in enumerate(visits):  # one master: one client per hour
        start, end = visit + timedelta(hours=hour), visit + timedelta(hours=hour + 1)
        session.add(Record(staff=salon.master, service=salon.service, client=client, starts_at=start, ends_at=end))
    session.flush()
    template = TEMPLATES["win_back"]
    publish(session, org, template.trigger_key, template.steps, **template.trigger_params)

    engine.on_event(Tick(ELEVEN - timedelta(minutes=1)))  # the scan runs at 11:00 only
    engine.on_event(Tick(ELEVEN))
    engine.on_event(Tick(ELEVEN + timedelta(days=1)))  # the same last visit: no second message

    assert [run.status for run in runs(session)] == ["success"]
    [(recipient, message)] = telegram.sent
    text = f"Клиент 1, давно вас не видели! Запишитесь: {links.booking(org)}"
    assert (recipient.telegram_chat_id, message.text, message.buttons) == (
        1,
        text,
        [("Отписаться", f"unsubscribe:{org.id}")],
    )
    [(recipient, letter)] = email.sent
    assert (recipient.email, letter.subject) == (consenting.email, "Ждём вас в «Салон»")
    assert letter.text == f"{text}\n\nОтписаться от рассылки: {links.unsubscribe(consenting)}"


def test_a_schedule_broadcast_stops_at_the_daily_cap(
    session: Session, org: Organization, engine: WorkflowEngine, telegram: FakeNotifier
) -> None:
    org.daily_broadcast_limit = 2
    for n in range(1, 4):
        subscriber(session, org, n, marketing_consent_at=ELEVEN, telegram_chat_id=n)
    publish(session, org, "record_created", [telegram_step("Вы записаны")])  # transactional: not counted
    publish(session, org, "schedule", [telegram_step("Скидка")], weekday="fri", time="11:00")

    engine.on_event(RecordCreated(org.id, record(client=ClientData("Клиент", "+375290000001"))))
    engine.on_event(Tick(ELEVEN + timedelta(days=1)))  # Saturday
    engine.on_event(Tick(ELEVEN))

    assert texts(telegram) == ["Вы записаны", "Скидка", "Скидка"]
    assert runs(session)[-1].steps[0].error == "Дневной лимит рассылки исчерпан"


def test_a_test_run_sends_the_client_messages_to_the_owner(
    session: Session, org: Organization, engine: WorkflowEngine, email: FakeNotifier, telegram: FakeNotifier
) -> None:
    letter = {"key": "send_email", "params": {"subject": "Запись", "text": "Вы записаны, {{client.name}}"}}
    workflows = WorkflowService(session)
    workflow = workflows.get(org, publish(session, org, "record_created", [telegram_step("Вы записаны"), letter]))

    run = engine.test(workflow.latest)
    assert [step.error for step in run.steps] == [
        "Тест: подключите свой Telegram в «Настройках», чтобы получать тестовые сообщения",
        None,
    ]
    assert [(recipient.email, message.text) for recipient, message in email.sent] == [
        (org.owner.email, "Вы записаны, Анна Тестова")
    ]

    org.owner_telegram_chat_id = 42
    engine.test(workflow.latest)
    assert [recipient.telegram_chat_id for recipient, _ in telegram.sent] == [42]
    assert telegram.senders == [None]  # the shared bot the owner linked


def test_nested_delay_and_retry_keep_the_original_step_path(
    session: Session, org: Organization, engine: WorkflowEngine
) -> None:
    flaky = FlakyNotifier()
    engine.toolbox = replace(engine.toolbox, telegram=flaky)
    check = {"field": "client.email", "operator": "filled"}
    branch = [{"key": "delay", "params": {"amount": 1}}, telegram_step("Ветка")]
    nested = {"key": "if", "params": check, "then": branch}
    outer = {"key": "if", "params": check, "then": [nested, telegram_step("Внешняя ветка")]}
    publish(session, org, "record_created", [outer, telegram_step("Основная цепочка")])

    engine.on_event(RecordCreated(org.id, record()))
    [run] = runs(session)
    assert (run.status, run.next_step) == ("waiting", 3)
    session.expire_all()
    engine.on_event(Tick(datetime.now(UTC) + timedelta(hours=2)))
    assert (run.status, run.next_step) == ("failed", 3)
    session.expire_all()
    engine.retry(run)
    assert (run.status, run.next_step) == ("success", 6)
    assert texts(flaky) == ["Ветка"]
    assert [(step.step_path, step.attempt) for step in run.steps] == [
        ("0", 1),
        ("0.then.0", 1),
        ("0.then.0.then.0", 1),
        ("0.then.0.then.1", 1),
        ("0.then.0.then.1", 2),
    ]
