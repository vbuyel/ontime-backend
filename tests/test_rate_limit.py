"""Phase 1.8: rate limiting."""
from __future__ import annotations

import pytest
from fakes import BUSINESS_DETAILS
from limits import parse

from core import rate_limit
from core.rate_limit import limiter, reset_rate_limits

PASSWORD = "CorrectHorse123!"


@pytest.fixture
def rate_limited(client):
    reset_rate_limits()
    limiter.enabled = True
    yield
    limiter.enabled = False
    reset_rate_limits()


def login(client, email="who@example.com", password="whatever-password"):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_sixth_login_in_a_minute_is_429_with_retry_after(client, rate_limited):
    statuses = [login(client).status_code for _ in range(5)]
    assert 429 not in statuses
    resp = login(client)
    assert resp.status_code == 429
    assert int(resp.headers["retry-after"]) > 0


def test_login_is_limited_per_email(client, rate_limited, monkeypatch):
    # A tighter per-account bucket than the per-IP one: the account bucket trips first.
    monkeypatch.setattr(rate_limit, "_login_email_item", parse("2/hour"))
    results = [login(client, email="victim@example.com").status_code for _ in range(3)]
    assert results == [422, 422, 429]  # wrong credentials, then throttled
    assert int(login(client, email="victim@example.com").headers["retry-after"]) > 0
    # Another account is unaffected.
    assert login(client, email="other@example.com").status_code == 422


def test_login_email_bucket_is_case_insensitive(client, rate_limited, monkeypatch):
    monkeypatch.setattr(rate_limit, "_login_email_item", parse("2/hour"))
    codes = [
        login(client, email=e).status_code
        for e in ("Victim@Example.com", "victim@example.com", "VICTIM@example.com")
    ]
    assert codes == [422, 422, 429]


def test_forgot_password_is_limited(client, rate_limited):
    codes = [
        client.post("/api/v1/auth/forgot-password", json={"email": "a@example.com"}).status_code
        for _ in range(4)
    ]
    assert codes == [202, 202, 202, 429]


def test_registration_is_limited(client, rate_limited):
    codes = [
        client.post(
            "/api/v1/auth/register/business",
            json={**BUSINESS_DETAILS, "organization_name": "O", "email": f"r{i}@example.com", "password": PASSWORD},
        ).status_code
        for i in range(11)
    ]
    assert codes[:10] == [201] * 10
    assert codes[10] == 429


def test_global_default_limit_applies(client, rate_limited):
    codes = [client.get("/api/v1/health").status_code for _ in range(101)]
    assert codes[:100] == [200] * 100
    assert codes[100] == 429


def test_limiter_is_off_by_default_in_tests(client):
    assert all(login(client).status_code != 429 for _ in range(8))
