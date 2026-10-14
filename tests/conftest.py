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
import re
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
    # Rate limiting is exercised explicitly in tests/test_rate_limit.py.
    os.environ["RATE_LIMIT_ENABLED"] = "false"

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
def _pin_environment_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's real ``.env`` must not change what the tests assert.

    Integrations that are optional in development (Google, AI waiver, GPU service) are
    forced to their "not configured / strict" state; a test that needs one sets it itself.
    """
    from core.config import settings

    monkeypatch.setattr(settings, "ai_subscription_required", True)
    monkeypatch.setattr(settings, "app_env", "test")
    monkeypatch.setattr(settings, "ai_global_daily_limit", 0)
    monkeypatch.setattr(settings, "local_image_url", "")
    for name in ("google_client_id", "google_client_secret", "token_encryption_key"):
        monkeypatch.setattr(settings, name, "")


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
# Time travel: the API refuses past bookings, so tests that need a booking which
# has already started (or a hold that ran out) adjust the row directly.
# ---------------------------------------------------------------------------
def _db_execute(sql: str, **params: Any) -> None:
    from sqlalchemy import text

    from database import engine

    with engine.begin() as conn:
        conn.execute(text(sql), params)


@pytest.fixture
def db_execute() -> Callable[..., None]:
    """Run a raw SQL statement (``:name`` parameters)."""
    return _db_execute


@pytest.fixture
def db_query() -> Callable[..., list[Any]]:
    """Run a raw SELECT and return its rows."""

    def run(sql: str, **params: Any) -> list[Any]:
        from sqlalchemy import text

        from database import engine

        with engine.begin() as conn:
            return list(conn.execute(text(sql), params).all())

    return run


@pytest.fixture
def start_booking_now() -> Callable[[str], None]:
    """Make a booking look like it started 30 minutes ago (and ends in 30)."""

    def apply(booking_id: str) -> None:
        _db_execute(
            "UPDATE bookings SET starts_at = now() - interval '30 minutes', "
            "ends_at = now() + interval '30 minutes' WHERE id = :id",
            id=booking_id,
        )

    return apply


@pytest.fixture
def expire_hold() -> Callable[[str], None]:
    """Make a ``held`` booking's TTL run out (without any background job)."""

    def apply(booking_id: str) -> None:
        _db_execute(
            "UPDATE bookings SET held_until = now() - interval '1 minute' WHERE id = :id",
            id=booking_id,
        )

    return apply


# ---------------------------------------------------------------------------
# Fake e-mail transport
# ---------------------------------------------------------------------------
class FakeEmailSender:
    """Collects outgoing e-mails instead of talking to SMTP.

    E-mails are queued by the API and sent by the worker. Reading ``sent_messages``
    first lets the worker catch up (``pump``), so tests assert on what a real worker
    would already have delivered.
    """

    def __init__(self) -> None:
        self._sent: list[Any] = []
        self.pump: Any = None  # set by the ``client`` fixture
        self.fail = False  # simulate an unreachable SMTP server
        self.attempts = 0  # every send() call, successful or not

    @property
    def sent_messages(self) -> list[Any]:
        if self.pump is not None:
            self.pump()
        return self._sent

    def send(self, message: Any) -> bool:
        self.attempts += 1
        if self.fail:
            return False
        self._sent.append(message)
        return True


@pytest.fixture
def email_sender(monkeypatch: pytest.MonkeyPatch) -> FakeEmailSender:
    import main

    sender = FakeEmailSender()
    monkeypatch.setattr(main, "SmtpEmailSender", lambda: sender)
    return sender


@pytest.fixture
def adapters(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Fake Stripe / S3 / Google / Telegram / AI, injected into the composition root."""
    from fakes import (
        FakeGateway,
        FakeGoogleApi,
        FakeImageProvider,
        FakeStorage,
        FakeTelegram,
    )

    import main
    from container import Adapters

    fakes = Adapters(
        gateway=FakeGateway(),
        storage=FakeStorage(),
        image_provider=FakeImageProvider(),
        google_api=FakeGoogleApi(),
        telegram=FakeTelegram(),
    )
    monkeypatch.setattr(main, "default_adapters", lambda: fakes)
    return fakes


@pytest.fixture
def client(email_sender: FakeEmailSender, adapters: Any) -> Iterator[Any]:
    from fastapi.testclient import TestClient

    from main import create_app
    from workers.runtime import make_pump

    app = create_app()
    email_sender.pump = make_pump(app.state.services)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def run_worker(client: Any) -> Callable[[], None]:
    """Let the background worker process everything that is currently due."""
    from workers.runtime import make_pump

    return make_pump(client.app.state.services)


# ---------------------------------------------------------------------------
# Seed-data factories (go through the public API, like a real client)
# ---------------------------------------------------------------------------
PASSWORD = "CorrectHorse123!"


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _bearer(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


def _login(client: Any, email: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _phone() -> str:
    # Unique, E.164-valid numbers: +1 (202) 555-xxxx style would be rejected by some
    # validators, so build a plausible UA number.
    return f"+38050{uuid.uuid4().int % 10_000_000:07d}"


@pytest.fixture
def anonymous_client(client: Any) -> Any:
    """A second client against the same app that never carries credentials."""
    from fastapi.testclient import TestClient

    return TestClient(client.app)


@pytest.fixture
def make_tenant(client: Any, run_worker: Callable[[], None]) -> Callable[..., dict]:
    """Register a business (organization + admin) and log the admin in.

    Returns ``{"organization": {...}, "user": {...}, "email", "password",
    "tokens", "headers"}``.
    """

    from fakes import BUSINESS_DETAILS

    def factory(**overrides: Any) -> dict:
        email = overrides.pop("email", f"{_unique('admin')}@example.com")
        password = overrides.pop("password", PASSWORD)
        payload = {
            **BUSINESS_DETAILS,
            "organization_name": _unique("org"),
            "timezone": "UTC",
            "email": email,
            "password": password,
            **overrides,
        }
        resp = client.post("/api/v1/auth/register/business", json=payload)
        assert resp.status_code == 201, resp.text
        user = resp.json()
        run_worker()  # deliver the welcome e-mail now, keeping mail order deterministic
        tokens = _login(client, email, password)
        headers = _bearer(tokens["access_token"])
        org = client.get(f"/api/v1/organizations/{user['organization_id']}")
        assert org.status_code == 200, org.text
        # Every booking saves a card, so a test business can charge.
        _db_execute(
            "UPDATE organizations SET stripe_account_id = :acct, stripe_charges_enabled = true "
            "WHERE id = :id",
            acct=f"acct_{user['organization_id'].replace('-', '')[:16]}",
            id=user["organization_id"],
        )
        return {
            "organization": org.json(),
            "user": user,
            "email": email,
            "password": password,
            "tokens": tokens,
            "headers": headers,
        }

    return factory


@pytest.fixture
def make_service(client: Any) -> Callable[..., dict]:
    def factory(tenant: dict, **overrides: Any) -> dict:
        payload = {
            "organization_id": tenant["organization"]["id"],
            "name": _unique("service"),
            "duration_minutes": 60,
            "cost": 50.0,
            "currency": "USD",
            **overrides,
        }
        resp = client.post("/api/v1/services", json=payload, headers=tenant["headers"])
        assert resp.status_code == 201, resp.text
        return resp.json()

    return factory


@pytest.fixture
def make_personnel(client: Any) -> Callable[..., dict]:
    def factory(
        tenant: dict,
        service_ids: list[str],
        work_start: time = time(9, 0),
        work_end: time = time(17, 0),
        **overrides: Any,
    ) -> dict:
        payload = {
            "organization_id": tenant["organization"]["id"],
            "name": _unique("master"),
            "service_ids": service_ids,
            "work_start": work_start.isoformat(),
            "work_end": work_end.isoformat(),
            **overrides,
        }
        resp = client.post("/api/v1/personnel", json=payload, headers=tenant["headers"])
        assert resp.status_code == 201, resp.text
        return resp.json()

    return factory


@pytest.fixture
def make_customer(client: Any) -> Callable[..., dict]:
    """Add a client to the tenant's client base."""

    def factory(tenant: dict, **overrides: Any) -> dict:
        payload = {
            "first_name": "Ada",
            "last_name": "Lovelace",
            "phone": _phone(),
            "email": f"{_unique('cust')}@example.com",
            **overrides,
        }
        resp = client.post("/api/v1/customers", json=payload, headers=tenant["headers"])
        assert resp.status_code == 201, resp.text
        return resp.json()

    return factory


@pytest.fixture
def make_customer_user(client: Any, run_worker: Callable[[], None]) -> Callable[..., dict]:
    """Self-service customer registration + login."""

    def factory(**overrides: Any) -> dict:
        email = overrides.pop("email", f"{_unique('customer')}@example.com")
        password = overrides.pop("password", PASSWORD)
        payload = {
            "first_name": "Grace",
            "last_name": "Hopper",
            "phone": _phone(),
            "email": email,
            "password": password,
            **overrides,
        }
        resp = client.post("/api/v1/auth/register/customer", json=payload)
        assert resp.status_code == 201, resp.text
        run_worker()
        tokens = _login(client, email, password)
        return {
            "user": resp.json(),
            "email": email,
            "password": password,
            "tokens": tokens,
            "headers": _bearer(tokens["access_token"]),
        }

    return factory


@pytest.fixture
def make_staff(client: Any, email_sender: FakeEmailSender) -> Callable[..., dict]:
    """Invite a master (admin action), accept the invitation from the e-mail, log in."""

    def factory(tenant: dict, personnel: dict, **overrides: Any) -> dict:
        email = overrides.pop("email", f"{_unique('staff')}@example.com")
        password = overrides.pop("password", PASSWORD)
        org_id = tenant["organization"]["id"]
        invite = client.post(
            f"/api/v1/organizations/{org_id}/invitations",
            json={"email": email, "personnel_id": personnel["id"]},
            headers=tenant["headers"],
        )
        assert invite.status_code == 201, invite.text
        message = next(m for m in reversed(email_sender.sent_messages) if m.to_email == email)
        token = re.search(r"token=([\w\-]+)", message.html_body).group(1)  # type: ignore[union-attr]
        accept = client.post(
            "/api/v1/auth/accept-invitation", json={"token": token, "password": password}
        )
        assert accept.status_code == 201, accept.text
        tokens = _login(client, email, password)
        return {
            "user": accept.json(),
            "email": email,
            "password": password,
            "tokens": tokens,
            "headers": _bearer(tokens["access_token"]),
        }

    return factory


@pytest.fixture
def booking_setup(
    client: Any,
    make_tenant: Callable[..., dict],
    make_service: Callable[..., dict],
    make_personnel: Callable[..., dict],
    make_customer: Callable[..., dict],
) -> dict:
    """Tenant + 60-min service + master (09:00-17:00 UTC) + client.

    The shared ``client`` is signed in as the tenant admin, so characterization
    tests can call the API directly; use ``anonymous_client`` or explicit
    ``headers=`` to act as somebody else.
    """
    tenant = make_tenant()
    service = make_service(tenant)
    master = make_personnel(tenant, [service["id"]])
    customer = make_customer(tenant)
    client.headers.update(tenant["headers"])
    return {
        "tenant": tenant,
        "organization": tenant["organization"],
        "service": service,
        "personnel": master,
        "customer": customer,
    }
