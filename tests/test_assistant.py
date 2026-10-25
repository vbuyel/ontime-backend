import json
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_llm, links, vault
from app.api.routers import telegram
from app.config import settings
from app.domain.entities import CallbackRequest, Client, Organization, Record, WorkflowRun
from app.domain.events import EventBus
from app.domain.ports import LLMReply
from app.domain.services.assistant import GAVE_UP, MAX_STEPS, AssistantAgent
from app.domain.services.credentials import CredentialService
from app.domain.services.workflows import WorkflowService
from app.domain.workflows.nodes import Toolbox
from app.main import app
from tests.conftest import Salon
from tests.fakes import FakeCalendar, FakeLLM, FakeNotifier, tool_call
from tests.test_public_booking import ANNA, NOON
from tests.test_telegram import OWN, OWN_SECRET, own_bot, post

CLIENT = {"name": "Иван", "phone": "+375291234567"}


def booking_dialog(salon: Salon) -> tuple[LLMReply, ...]:
    book: dict[str, Any] = {"service_id": salon.service.id, "staff_id": salon.master.id, "starts_at": NOON.isoformat()}
    return (
        tool_call("find_slots", service_id=salon.service.id, date="2030-01-15"),
        tool_call("book", **book, name=ANNA["name"], phone=ANNA["phone"]),
        LLMReply("Готово! Вы записаны на стрижку.", [], {}),
    )


def agent(session: Session, llm: FakeLLM) -> AssistantAgent:
    credentials = CredentialService(session, vault, {})
    toolbox = Toolbox(FakeCalendar(), credentials, FakeNotifier(), FakeNotifier(), links, llm, EventBus())
    return toolbox.assistant(session)


def tool_results(llm: FakeLLM) -> list[dict]:
    return [json.loads(m["content"]) for m in llm.conversations[-1] if m["role"] == "tool"]


@pytest.fixture
def chat_llm(client: TestClient, session: Session, org: Organization, salon: Salon) -> FakeLLM:
    """The organization with its template workflows and two free hours; the API talks to the returned fake LLM."""
    WorkflowService(session).install_templates(org)
    session.flush()
    for hours in (0, 2):
        salon.work(NOON + timedelta(hours=hours), NOON + timedelta(hours=hours + 1))
    llm = FakeLLM(*booking_dialog(salon))
    app.dependency_overrides[get_llm] = lambda: llm
    return llm


def test_loop_stops_after_max_steps(session: Session, org: Organization) -> None:
    llm = FakeLLM(tool_call("request_callback"))

    assert agent(session, llm).reply(org, [], "?") == GAVE_UP
    assert len(llm.conversations) == MAX_STEPS


def test_unknown_tool_and_bad_arguments_are_reported_to_the_model(session: Session, org: Organization) -> None:
    llm = FakeLLM(
        tool_call("drop_database"),
        tool_call("request_callback", note="Хочет скидку", name="И", phone="1"),
        tool_call("request_callback", note="Хочет скидку", **CLIENT),
        tool_call("find_slots", service_id="1", date="2030-01-15"),
        LLMReply("Администратор перезвонит.", [], {}),
    )

    assert agent(session, llm).reply(org, [{"role": "user", "content": "Привет"}], "?") == "Администратор перезвонит."
    unknown, invalid, callback, no_service = tool_results(llm)
    assert unknown == {"error": "Неизвестный инструмент: drop_database"}
    assert invalid["error"].startswith("Неверные параметры")
    assert callback == {"status": "ok"}
    assert no_service == {"error": "Услуга не найдена"}
    assert session.scalars(select(CallbackRequest.note)).one() == "Хочет скидку"
    system, *rest = llm.conversations[0]
    assert "«Салон»" in system["content"] and "Онлайн-запись не подключена" in system["content"]
    assert rest == [{"role": "user", "content": "Привет"}, {"role": "user", "content": "?"}]


def test_web_chat_finds_slots_and_books(
    client: TestClient, session: Session, org: Organization, salon: Salon, chat_llm: FakeLLM
) -> None:
    response = client.post("/api/public/salon/assistant/chat", json={"history": [], "text": "Хочу на стрижку"})

    assert response.json()["reply"] == "Готово! Вы записаны на стрижку."
    slots, booked = tool_results(chat_llm)
    assert [slot["when"] for slot in slots["slots"]] == [
        "вторник, 15 января 2030 года, 12:00",
        "вторник, 15 января 2030 года, 14:00",
    ]
    assert booked["status"] == "awaiting_confirmation" and booked["link"].startswith(f"{settings.public_base_url}/c/")
    assert " года, " in booked["confirm_by"]  # said aloud, like the slots
    record = session.scalars(select(Record)).one()
    assert (record.starts_at, record.client.phone, record.client.name) == (NOON, ANNA["phone"], "Анна")
    assert list(salon.records) == [record.event_id]
    assert f"{salon.service.id}: Стрижка — 60 мин, 45 BYN" in chat_llm.conversations[0][0]["content"]
    assert session.scalars(select(WorkflowRun.status)).all() == ["success"]  # visible in the owner's executions


def test_web_chat_without_a_published_workflow_is_answered_by_the_ai_directly(
    client: TestClient, session: Session, org: Organization, chat_llm: FakeLLM
) -> None:
    workflows = WorkflowService(session)
    for workflow in workflows.all(org):
        workflows.unpublish(workflow)
    chat_llm.replies = [LLMReply("Здравствуйте! Чем помочь?", [], {})]

    response = client.post("/api/public/salon/assistant/chat", json={"history": [], "text": "Привет"})
    assert response.json()["reply"] == "Здравствуйте! Чем помочь?"
    assert session.scalars(select(WorkflowRun)).all() == []


def test_telegram_message_is_answered_by_the_ai_with_the_chat_history(
    client: TestClient, session: Session, org: Organization, salon: Salon, chat_llm: FakeLLM
) -> None:
    telegram.chats.clear()
    own_bot(session, org)
    session.add(Client(organization_id=org.id, phone=ANNA["phone"], name="Анна", telegram_chat_id=55))
    session.flush()
    chat_llm.replies = [LLMReply("Есть 12:00 и 14:00.", [], {}), *booking_dialog(salon)[1:]]
    message = {"chat": {"id": 55}, "from": {"id": 55}}

    first = post(client, message | {"text": "Хочу на стрижку 15 января после 11"}, OWN, OWN_SECRET)
    second = post(client, message | {"text": "Давайте в 12"}, OWN, OWN_SECRET)

    assert first == {"method": "sendMessage", "chat_id": 55, "text": "Есть 12:00 и 14:00."}
    assert second["text"] == "Готово! Вы записаны на стрижку."
    system, *history = chat_llm.conversations[1]
    assert "Клиент: Анна, телефон +375291112233" in system["content"]
    assert history == [
        {"role": "user", "content": "Хочу на стрижку 15 января после 11"},
        {"role": "assistant", "content": "Есть 12:00 и 14:00."},
        {"role": "user", "content": "Давайте в 12"},
    ]
    assert len(session.scalars(select(Record)).all()) == 1
