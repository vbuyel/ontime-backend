from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from app.api.deps import get_llm, get_speech
from app.domain.clock import MINSK
from app.domain.entities import AiSession, Organization
from app.domain.errors import QuotaExhausted
from app.domain.ports import LLMReply
from app.domain.services.usage import DAILY_VOICE_SECONDS, UsageService
from app.main import app
from tests.fakes import FakeLLM

LATE = datetime(2026, 10, 31, 23, 30, tzinfo=MINSK)
NEXT_DAY = datetime(2026, 11, 1, 0, 10, tzinfo=MINSK)  # still Oct 31 in UTC


def spend(session: Session, org: Organization, seconds: int, at: datetime | None = None) -> None:
    session.add(AiSession(organization_id=org.id, channel="voice", started_at=at or datetime.now(UTC), seconds=seconds))
    session.flush()


def test_usage_sums_the_minsk_day_and_resets_at_midnight(session: Session, org: Organization) -> None:
    for seconds, at in ((600, LATE - timedelta(days=1)), (300, LATE), (60, NEXT_DAY)):
        spend(session, org, seconds, at)
    usage = UsageService(session, now=lambda: LATE)

    assert usage.remaining_seconds(org) == DAILY_VOICE_SECONDS - 300
    usage.now = lambda: NEXT_DAY
    assert usage.remaining_seconds(org) == DAILY_VOICE_SECONDS - 60


def test_start_requires_minutes(session: Session, org: Organization) -> None:
    usage = UsageService(session)
    usage.start(org, "voice")
    spend(session, org, DAILY_VOICE_SECONDS)
    with pytest.raises(QuotaExhausted):
        usage.start(org, "voice")


def test_voice_is_refused_without_minutes(client: TestClient, session: Session, org: Organization) -> None:
    spend(session, org, DAILY_VOICE_SECONDS)
    assert client.get(f"/api/public/{org.slug}").json()["ai_voice"] is False

    with client.websocket_connect(f"/ws/public/{org.slug}/voice") as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_bytes()
    assert (closed.value.code, closed.value.reason) == (4002, "Лимит минут на сегодня исчерпан")


def test_voice_answers_then_closes_when_minutes_run_out(
    client: TestClient, session: Session, org: Organization
) -> None:
    spend(session, org, DAILY_VOICE_SECONDS - 1)
    assert client.get(f"/api/public/{org.slug}").json()["ai_voice"] is True
    app.dependency_overrides[get_llm] = lambda: FakeLLM(LLMReply("Стрижка стоит 30 BYN.", [], {}))

    with client.websocket_connect(f"/ws/public/{org.slug}/voice") as ws:
        ws.send_bytes(b"webm")
        assert ws.receive_json() == {"user": "Сколько стоит стрижка?", "reply": "Стрижка стоит 30 BYN."}
        assert ws.receive_bytes() == "mp3:Стрижка стоит 30 BYN.".encode()
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_bytes()

    assert closed.value.code == 4002
    assert session.scalars(select(AiSession.seconds).order_by(AiSession.id.desc())).first() == 1
    assert UsageService(session).remaining_seconds(org) == 0


def test_voice_closes_with_a_reason_when_models_are_unavailable(
    client: TestClient, session: Session, org: Organization
) -> None:
    def unavailable() -> None:
        raise OSError("huggingface.co unreachable")

    app.dependency_overrides[get_speech] = lambda: unavailable
    with client.websocket_connect(f"/ws/public/{org.slug}/voice") as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_bytes()

    assert (closed.value.code, closed.value.reason) == (4000, "Голосовой помощник временно недоступен")
    assert session.scalars(select(AiSession).filter_by(organization_id=org.id)).all() == []  # no call was started
