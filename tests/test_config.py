"""Settings validation and CORS behaviour."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from core.config import Settings

DB = "postgresql+psycopg://localhost/x"


def make(**kwargs):
    return Settings(_env_file=None, **kwargs)  # type: ignore[call-arg]


def test_secret_key_is_required(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(ValidationError):
        make(database_url=DB)


def test_short_secret_key_is_rejected():
    with pytest.raises(ValidationError):
        make(database_url=DB, secret_key="too-short")


def test_cors_origins_are_parsed_from_comma_separated_string():
    s = make(database_url=DB, secret_key="x" * 32, cors_origins="http://a.test, http://b.test")
    assert s.cors_origins == ["http://a.test", "http://b.test"]


def test_cors_wildcard_is_rejected():
    with pytest.raises(ValidationError):
        make(database_url=DB, secret_key="x" * 32, cors_origins="*")


def test_cors_does_not_allow_any_origin(client):
    allowed = client.get("/api/v1/health", headers={"Origin": "http://localhost:3000"})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"

    evil = client.get("/api/v1/health", headers={"Origin": "http://evil.test"})
    assert evil.headers.get("access-control-allow-origin") not in ("*", "http://evil.test")
