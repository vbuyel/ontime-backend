import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

os.environ.setdefault("JWT_SECRET", "test-jwt-secret-of-sufficient-length-32b")
os.environ.setdefault("TOKEN_SECRET", "test-token-secret")
os.environ.setdefault("CREDENTIALS_KEY", "UnR8QGg-F6MO0rmkMAiddHeY-jKNOJCVLuEELgKgrZU=")

from app.adapters.db import engine, get_session  # noqa: E402
from app.api.deps import (  # noqa: E402
    current_org,
    get_bus,
    get_calendar,
    get_email,
    get_market_cache,
    get_registry,
    get_slots_cache,
    get_speech,
    get_telegram,
    vault,
)
from app.domain.entities import Credential, Organization, Service, Staff, User  # noqa: E402
from app.domain.events import EventBus  # noqa: E402
from app.domain.ports import CalendarEvent  # noqa: E402
from app.domain.services.calendar_sync import CalendarSyncService  # noqa: E402
from app.domain.services.credentials import CredentialService  # noqa: E402
from app.domain.services.market import BusyCache  # noqa: E402
from app.main import app  # noqa: E402
from tests.fakes import FakeCalendar, FakeNotifier, FakeRegistry, FakeSTT, FakeTTS  # noqa: E402


@pytest.fixture(scope="session")
def migrated() -> None:
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture
def session(migrated: None) -> Iterator[Session]:
    with engine.connect() as connection, connection.begin() as transaction:
        yield Session(bind=connection, join_transaction_mode="create_savepoint")
        transaction.rollback()


@pytest.fixture
def org(session: Session) -> Organization:
    user = User(email="salon@ontime.by", password_hash="x", first_name="А", last_name="Б")
    org = Organization(owner=user, name="Салон", slug="salon", unp="190000001")
    session.add(org)
    session.flush()
    return org


@pytest.fixture
def email() -> FakeNotifier:
    return FakeNotifier()


@pytest.fixture
def telegram() -> FakeNotifier:
    return FakeNotifier()


@pytest.fixture
def client(session: Session, email: FakeNotifier, telegram: FakeNotifier) -> Iterator[TestClient]:
    app.dependency_overrides = {
        get_session: lambda: session,
        get_registry: lambda: FakeRegistry(),
        get_email: lambda: email,
        get_telegram: lambda: telegram,
        get_speech: lambda: lambda: (FakeSTT(), FakeTTS()),
        get_bus: lambda: EventBus(),  # tests that need the workflows subscribe them to a bus of their own
        get_market_cache: lambda: BusyCache(),
        get_slots_cache: lambda: None,
    }
    yield TestClient(app)
    app.dependency_overrides = {}


@pytest.fixture
def owner(client: TestClient, org: Organization) -> TestClient:
    """The API client signed in as the organization's owner."""
    app.dependency_overrides[current_org] = lambda: org
    return client


@dataclass
class Salon:
    """Google is connected; master Оксана does «Стрижка» (1 h, 45 BYN) and has her two calendars."""

    calendar: FakeCalendar
    service: Service
    master: Staff
    sync: CalendarSyncService

    def work(self, start: datetime, end: datetime) -> None:
        """Oksana's working hours in her «рабочие часы» calendar."""
        hours = self.master.calendar.hours_calendar_id
        self.calendar.put("r", hours, f"hours{len(self.calendar.events[hours])}", CalendarEvent("Работаю", start, end))

    @property
    def records(self) -> dict[str, CalendarEvent]:
        """The events of Oksana's «записи» calendar."""
        return self.calendar.events[self.master.calendar.google_calendar_id]


@pytest.fixture
def salon(client: TestClient, session: Session, org: Organization) -> Salon:
    secret = vault.seal({"refresh_token": "r"})
    session.add(Credential(organization_id=org.id, kind="google", external_id="salon@gmail.com", secret=secret))
    service = Service(organization_id=org.id, title="Стрижка", duration_min=60, price=Decimal(45))
    master = Staff(organization_id=org.id, name="Оксана", services=[service])
    session.add(master)
    session.flush()
    calendar = FakeCalendar()
    app.dependency_overrides[get_calendar] = lambda: calendar
    sync = CalendarSyncService(session, calendar, CredentialService(session, vault, {}), EventBus())
    sync.setup(org.id)
    return Salon(calendar, service, master, sync)
