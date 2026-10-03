"""Shared test infrastructure.

The test database is always PostgreSQL (the booking logic relies on
``EXCLUDE USING gist``, ``btree_gist`` and ``JSONB``):

* if ``TEST_DATABASE_URL`` is set, that database is used (CI service container,
  or a local ``on_time_test`` database) — it is migrated once per session;
* otherwise a throw-away ``postgres:16-alpine`` container is started via
  ``testcontainers``.

Settings are read at import time, so the environment is prepared in
``pytest_configure`` — before any test module imports ``main``.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from datetime import time
from typing import Any

import pytest

_container: Any = None

TEST_SECRET_KEY = "test-secret-key-that-is-at-least-32-characters-long"


def _to_sqlalchemy_url(url: str) -> str:
    for prefix in ("postgresql+psycopg2://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def pytest_configure(config: pytest.Config) -> None:
    global _container

    os.environ["SECRET_KEY"] = TEST_SECRET_KEY
    os.environ["APP_ENV"] = "development"
    os.environ["CORS_ORIGINS"] = "http://localhost:3000"

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        from testcontainers.postgres import PostgresContainer

        _container = PostgresContainer("postgres:16-alpine", driver="psycopg")
        _container.start()
        url = _container.get_connection_url()
    os.environ["DATABASE_URL"] = _to_sqlalchemy_url(url)

    from alembic.config import Config

    from alembic import command

    command.upgrade(Config("alembic.ini"), "head")


def pytest_unconfigure(config: pytest.Config) -> None:
    if _container is not None:
        _container.stop()


# ---------------------------------------------------------------------------
# Database isolation
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _truncate_tables() -> Iterator[None]:
    """Empty every table after each test (schema and extensions stay)."""
    yield
    from sqlalchemy import text

    from database import Base, engine

    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


# ---------------------------------------------------------------------------
# Fake e-mail transport
# ---------------------------------------------------------------------------
class FakeEmailSender:
    """Collects outgoing e-mails instead of talking to SMTP."""

    def __init__(self) -> None:
        self.sent_messages: list[Any] = []

    def send(self, message: Any) -> bool:
        self.sent_messages.append(message)
        return True


@pytest.fixture
def email_sender(monkeypatch: pytest.MonkeyPatch) -> FakeEmailSender:
    import main

    sender = FakeEmailSender()
    monkeypatch.setattr(main, "SmtpEmailSender", lambda: sender)
    return sender


@pytest.fixture
def client(email_sender: FakeEmailSender) -> Iterator[Any]:
    from fastapi.testclient import TestClient

    from main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# Seed-data factories (go through the public API, like a real client)
# ---------------------------------------------------------------------------
def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def make_organization(client: Any) -> Callable[..., dict]:
    def factory(**overrides: Any) -> dict:
        payload = {"name": _unique("org"), "timezone": "UTC", **overrides}
        resp = client.post("/api/v1/organizations", json=payload)
        assert resp.status_code == 201, resp.text
        return resp.json()

    return factory


@pytest.fixture
def make_service(client: Any) -> Callable[..., dict]:
    def factory(organization_id: str, **overrides: Any) -> dict:
        payload = {
            "organization_id": organization_id,
            "name": _unique("service"),
            "duration_minutes": 60,
            "cost": 50.0,
            "currency": "USD",
            **overrides,
        }
        resp = client.post("/api/v1/services", json=payload)
        assert resp.status_code == 201, resp.text
        return resp.json()

    return factory


@pytest.fixture
def make_personnel(client: Any) -> Callable[..., dict]:
    def factory(
        organization_id: str,
        service_ids: list[str],
        work_start: time = time(9, 0),
        work_end: time = time(17, 0),
        **overrides: Any,
    ) -> dict:
        payload = {
            "organization_id": organization_id,
            "name": _unique("master"),
            "service_ids": service_ids,
            "work_start": work_start.isoformat(),
            "work_end": work_end.isoformat(),
            **overrides,
        }
        resp = client.post("/api/v1/personnel", json=payload)
        assert resp.status_code == 201, resp.text
        return resp.json()

    return factory


@pytest.fixture
def make_customer(client: Any) -> Callable[..., dict]:
    def factory(**overrides: Any) -> dict:
        payload = {
            "first_name": "Ada",
            "last_name": "Lovelace",
            "phone": "+15550001111",
            "email": f"{_unique('cust')}@example.com",
            **overrides,
        }
        resp = client.post("/api/v1/customers", json=payload)
        assert resp.status_code == 201, resp.text
        return resp.json()

    return factory


@pytest.fixture
def make_user(client: Any) -> Callable[..., dict]:
    """Register a user and log in. Returns ``{"user", "password", "headers"}``."""

    def factory(organization_id: str, role: str = "staff", **overrides: Any) -> dict:
        email = overrides.pop("email", f"{_unique('user')}@example.com")
        password = overrides.pop("password", "CorrectHorse123!")
        resp = client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": password,
                "organization_id": organization_id,
                "role": role,
            },
        )
        assert resp.status_code == 201, resp.text
        user = resp.json()
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert login.status_code == 200, login.text
        tokens = login.json()
        return {
            "user": user,
            "password": password,
            "tokens": tokens,
            "headers": {"Authorization": f"Bearer {tokens['access_token']}"},
        }

    return factory


@pytest.fixture
def booking_setup(
    make_organization: Callable[..., dict],
    make_service: Callable[..., dict],
    make_personnel: Callable[..., dict],
    make_customer: Callable[..., dict],
) -> dict:
    """Organization + 60-min service + master (09:00–17:00 UTC) + customer."""
    org = make_organization()
    service = make_service(org["id"])
    master = make_personnel(org["id"], [service["id"]])
    customer = make_customer()
    return {"organization": org, "service": service, "personnel": master, "customer": customer}

