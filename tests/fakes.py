import json
from datetime import datetime
from typing import Any

import httpx

from app.domain.clock import MINSK
from app.domain.ports import (
    CalendarEvent,
    CalendarSync,
    CompanyInfo,
    CompanyRegistry,
    LLMClient,
    LLMReply,
    Message,
    Notifier,
    OAuthConnector,
    Recipient,
    SenderCredential,
    Span,
    SpeechToText,
    TextToSpeech,
    ToolCall,
)

SALON = CompanyInfo("ООО «Салон»", "г. Минск")
SIGNUP = {
    "org_name": "Салон Шарм",
    "unp": "190000001",
    "address": "г. Минск",
    "phone": "+375291234567",
    "last_name": "Иванова",
    "first_name": "Анна",
    "email": "anna@example.by",
    "password": "секрет123",
}


class FakeRegistry(CompanyRegistry):
    def __init__(self, result: CompanyInfo | None | Exception = SALON) -> None:
        self.result = result

    def lookup(self, unp: str) -> CompanyInfo | None:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeNotifier(Notifier):
    def __init__(self) -> None:
        self.sent: list[tuple[Recipient, Message]] = []
        self.senders: list[SenderCredential | None] = []

    def send(self, sender: SenderCredential | None, recipient: Recipient, message: Message) -> None:
        self.senders.append(sender)
        self.sent.append((recipient, message))


def tool_call(tool: str, /, **arguments: Any) -> LLMReply:
    call = ToolCall(f"call-{tool}", tool, json.dumps(arguments, default=str))
    return LLMReply("", [call], {"role": "assistant", "content": None, "tool_calls": [call.__dict__]})


class FakeLLM(LLMClient):
    """Plays the scripted replies in order, repeating the last one; records every conversation it was sent."""

    def __init__(self, *replies: LLMReply) -> None:
        self.replies = list(replies)
        self.conversations: list[list[dict[str, Any]]] = []

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply:
        self.conversations.append(list(messages))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


class FakeSTT(SpeechToText):
    def __init__(self, text: str = "Сколько стоит стрижка?") -> None:
        self.text = text

    def transcribe(self, audio: bytes) -> str:
        return self.text


class FakeTTS(TextToSpeech):
    def synthesize(self, text: str) -> bytes:
        return f"mp3:{text}".encode()


class FakeConnector(OAuthConnector):
    """Accepts any form and stores `secret` (or the form itself) under `external_id`."""

    def __init__(self, external_id: str = "1", secret: dict[str, Any] | None = None) -> None:
        self.external_id = external_id
        self.secret = secret
        self.tested: list[dict[str, Any]] = []

    def authorize_url(self, state: str) -> str:
        return f"https://accounts.google.com/o/oauth2/auth?state={state}"

    def connect(self, form: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        return self.external_id, self.secret or form

    def test(self, secret: dict[str, Any]) -> None:
        self.tested.append(secret)


class FakeCalendar(CalendarSync):
    """Every calendar's events by id. Changes, ours and those `edit` makes as a master in Google, wait in `pending`
    for the next `changes` call."""

    def __init__(self) -> None:
        self.events: dict[str, dict[str, CalendarEvent]] = {}
        self.pending: dict[str, dict[str, CalendarEvent | None]] = {}
        self.shared: list[tuple[str, str]] = []

    def create_calendar(self, token: str, title: str) -> str:
        calendar_id = f"cal-{len(self.events) + 1}"
        self.events[calendar_id], self.pending[calendar_id] = {}, {}
        return calendar_id

    def share(self, token: str, calendar_id: str, email: str) -> None:
        self.shared.append((calendar_id, email))

    def put(self, token: str, calendar_id: str, event_id: str, event: CalendarEvent) -> None:
        self.edit(calendar_id, event_id, event)

    def delete(self, token: str, calendar_id: str, event_id: str) -> None:
        self.edit(calendar_id, event_id, None)

    def busy(self, token: str, calendar_ids: list[str], start: datetime, end: datetime) -> dict[str, list[Span]]:
        return {
            calendar_id: sorted(
                (event.starts_at, event.ends_at)
                for event in self.events[calendar_id].values()
                if event.starts_at < end and event.ends_at > start
            )
            for calendar_id in calendar_ids
        }

    def events_between(self, token: str, calendar_id: str, start: datetime, end: datetime) -> dict[str, CalendarEvent]:
        return {
            key: event
            for key, event in self.events[calendar_id].items()
            if event.starts_at < end and event.ends_at > start
        }

    def changes(
        self, token: str, calendar_id: str, sync_token: str | None
    ) -> tuple[dict[str, CalendarEvent | None], str]:
        changed, self.pending[calendar_id] = self.pending[calendar_id], {}
        return changed, "sync"

    def watch(self, token: str, calendar_id: str, channel_id: str) -> datetime:
        return datetime(2030, 1, 8, tzinfo=MINSK)

    def edit(self, calendar_id: str, event_id: str, event: CalendarEvent | None) -> None:
        if event is None:
            self.events[calendar_id].pop(event_id, None)
        else:
            self.events[calendar_id][event_id] = event
        self.pending[calendar_id][event_id] = event


class Router(httpx.MockTransport):
    """Answers `(method, path)` with canned JSON and records every request."""

    def __init__(self, routes: dict[tuple[str, str], tuple[int, Any]]) -> None:
        self.requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            code, body = routes.get((request.method, request.url.path), (404, {"meta": {"message": "Не найдено"}}))
            return httpx.Response(code, json=body)

        super().__init__(handle)
