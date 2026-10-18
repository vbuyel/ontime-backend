"""Task 2: AI runs through hosted APIs only (no self-hosted GPU service)."""
from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from core.config import Settings
from services.ai.ports import TextModel
from services.ai.text import (
    CloudflareTextModel,
    FallbackTextModel,
    OpenAITextModel,
    build_text_model,
    parse_json_object,
)

DB = "postgresql+psycopg://localhost/x"


def make(**kwargs):
    return Settings(  # type: ignore[call-arg]
        _env_file=None, database_url=DB, secret_key="x" * 32, **kwargs
    )


# ------------------------------------------------------------------------------ settings
def test_local_provider_is_gone_and_says_so():
    with pytest.raises(ValidationError, match="removed"):
        make(ai_provider="local")
    with pytest.raises(ValidationError):
        make(ai_provider="gpu")
    assert make(ai_provider="OpenAI").ai_provider == "OpenAI"


def test_no_local_image_settings_remain():
    names = set(Settings.model_fields)
    assert not {n for n in names if n.startswith("local_image")}


def test_pinned_provider_without_its_key_is_unconfigured(monkeypatch):
    from core.config import settings
    from services.ai.provider import UnconfiguredProvider, build_provider

    monkeypatch.setattr(settings, "ai_provider", "cloudflare")
    monkeypatch.setattr(settings, "cloudflare_account_id", "")
    monkeypatch.setattr(settings, "openai_api_key", "sk-test")
    assert isinstance(build_provider(), UnconfiguredProvider)


def test_no_region_parser_means_the_result_is_left_as_drawn(monkeypatch):
    from services.ai.guard import build_region_parser

    assert build_region_parser() is None


def test_required_guard_fails_the_job_when_there_is_no_parser(monkeypatch):
    from core.config import settings
    from services.ai.worker import GenerationWorker
    from services.exceptions import ExternalServiceError

    monkeypatch.setattr(settings, "ai_guard_required", True)
    worker = GenerationWorker.__new__(GenerationWorker)
    worker._region_parser = None
    assert worker._guard(b"src", b"out", []) == b"out"  # nothing to protect
    with pytest.raises(ExternalServiceError):
        worker._guard(b"src", b"out", ["hairstyle"])
    monkeypatch.setattr(settings, "ai_guard_required", False)
    assert worker._guard(b"src", b"out", ["hairstyle"]) == b"out"


# ---------------------------------------------------------------------------- text models
def test_json_object_is_found_in_a_chatty_answer():
    assert parse_json_object('{"a": 1}') == {"a": 1}
    assert parse_json_object('Sure!\n```json\n{"intent": "book"}\n```') == {"intent": "book"}
    assert parse_json_object("no json here") is None
    assert parse_json_object("[1, 2]") is None
    assert parse_json_object('{"broken": ') is None
    assert parse_json_object("{" + "x" * 5000) is None


def transport(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_cloudflare_text_model_reads_both_answer_shapes():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        body = (
            {"result": {"response": '{"ok": true}'}}
            if len(seen) == 1
            else {"result": {"choices": [{"message": {"content": '{"ok": 2}'}}]}}
        )
        return httpx.Response(200, json=body)

    model = CloudflareTextModel("acc", "tok", "@cf/m")
    model._http = transport(handler)
    assert model.complete_json("sys", "hi") == {"ok": True}
    assert model.complete_json("sys", "hi") == {"ok": 2}
    assert seen[0]["messages"][0] == {"role": "system", "content": "sys"}


def test_openai_text_model_asks_for_json_and_survives_errors():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"x": 1}'}}]})
        return httpx.Response(500)

    model = OpenAITextModel("sk-test", "gpt-test")
    model._http = transport(handler)
    assert model.complete_json("s", "u") == {"x": 1}
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[0]["model"] == "gpt-test"
    assert model.complete_json("s", "u") is None  # provider trouble never raises


def test_fallback_text_model_moves_on_until_one_answers():
    class Fixed(TextModel):
        def __init__(self, answer):
            self.answer = answer

        def complete_json(self, system, user):
            return self.answer

    chain = FallbackTextModel([Fixed(None), Fixed({"from": "second"}), Fixed({"from": "third"})])
    assert chain.complete_json("s", "u") == {"from": "second"}
    assert FallbackTextModel([Fixed(None)]).complete_json("s", "u") is None


def test_build_text_model_follows_the_configured_keys(monkeypatch):
    from core.config import settings

    for name, value in (
        ("ai_provider", "auto"),
        ("cloudflare_account_id", ""),
        ("cloudflare_api_token", ""),
        ("openai_api_key", ""),
    ):
        monkeypatch.setattr(settings, name, value)
    assert build_text_model() is None
    monkeypatch.setattr(settings, "openai_api_key", "sk-test")
    assert isinstance(build_text_model(), FallbackTextModel)
    monkeypatch.setattr(settings, "cloudflare_account_id", "acc")
    monkeypatch.setattr(settings, "cloudflare_api_token", "tok")
    monkeypatch.setattr(settings, "ai_provider", "cloudflare")
    assert isinstance(build_text_model(), CloudflareTextModel)
    monkeypatch.setattr(settings, "ai_provider", "openai")
    assert isinstance(build_text_model(), OpenAITextModel)
    monkeypatch.setattr(settings, "cloudflare_text_model", "")
    monkeypatch.setattr(settings, "ai_provider", "cloudflare")
    assert build_text_model() is None
