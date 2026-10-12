"""AI camera: transient Gemini errors ("503 high demand") must not break the stream."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from realtime_camera import gemini

OVERLOADED = Exception(
    "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently "
    "experiencing high demand.', 'status': 'UNAVAILABLE'}}"
)


class FlakyModels:
    def __init__(self, failures: int, text: str = "Add a short beard") -> None:
        self.failures = failures
        self.calls = 0
        self.text = text

    async def generate_content(self, **_kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            raise OVERLOADED
        return SimpleNamespace(text=self.text)


@pytest.fixture
def fast(monkeypatch):
    async def instant(_seconds: float) -> None:
        return None

    monkeypatch.setattr(gemini.asyncio, "sleep", instant)
    monkeypatch.setattr(gemini, "_enrich_cooldown_until", 0.0)


def _client(models: FlakyModels):
    return SimpleNamespace(aio=SimpleNamespace(models=models))


def test_enrichment_retries_a_503_and_then_succeeds(monkeypatch, fast):
    models = FlakyModels(failures=2)
    monkeypatch.setattr(gemini, "get_genai_client", lambda: _client(models))
    out = asyncio.run(gemini.enrich_prompt_with_gemini(object(), "Добавь бороду"))
    assert out == "Add a short beard"
    assert models.calls == 3


def test_enrichment_falls_back_to_the_plain_prompt_and_backs_off(monkeypatch, fast):
    models = FlakyModels(failures=99)
    monkeypatch.setattr(gemini, "get_genai_client", lambda: _client(models))
    assert asyncio.run(gemini.enrich_prompt_with_gemini(object(), "Добавь бороду")) == "Добавь бороду"
    calls = models.calls
    # During the cooldown the overloaded model is not asked again.
    assert asyncio.run(gemini.enrich_prompt_with_gemini(object(), "Добавь бороду")) == "Добавь бороду"
    assert models.calls == calls


def test_a_non_transient_error_is_not_retried(monkeypatch, fast):
    class Denied(FlakyModels):
        async def generate_content(self, **_kwargs):
            self.calls += 1
            raise Exception("403 PERMISSION_DENIED api key invalid")

    models = Denied(failures=0)
    monkeypatch.setattr(gemini, "get_genai_client", lambda: _client(models))
    assert asyncio.run(gemini.enrich_prompt_with_gemini(object(), "x y")) == "x y"
    assert models.calls == 1


def test_overload_cooldown_is_short_not_fifteen_minutes():
    assert gemini._parse_retry_seconds(OVERLOADED) == 10.0
    assert gemini._parse_retry_seconds(Exception("429 RESOURCE_EXHAUSTED")) == 15 * 60


def test_quota_cooldown_is_capped_so_the_camera_recovers_after_billing_is_fixed(monkeypatch):
    monkeypatch.setattr(gemini, "_image_edit_cooldown_until", 0.0)
    gemini._set_image_cooldown(6 * 3600, reason="429 RESOURCE_EXHAUSTED")
    assert gemini.image_edit_cooldown_remaining() <= gemini.GEMINI_MAX_COOLDOWN_S
    assert gemini.image_edit_cooldown_remaining() > 0
