from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Recipient:
    email: str | None = None
    telegram_chat_id: int | None = None


@dataclass(frozen=True)
class Message:
    subject: str
    text: str
    buttons: list[tuple[str, str]] | None = None  # Telegram: (label, callback data)
    reply_to: str | None = None  # email


@dataclass(frozen=True)
class CompanyInfo:
    name: str
    address: str


SenderCredential = dict[str, Any]  # the decrypted secret of the business's own bot or SMTP account


class Notifier(ABC):
    @abstractmethod
    def send(self, sender: SenderCredential | None, recipient: Recipient, message: Message) -> None:
        """`sender` None = OnTime's shared bot or email relay."""


@dataclass(frozen=True)
class CalendarEvent:
    title: str
    starts_at: datetime
    ends_at: datetime
    description: str = ""


Span = tuple[datetime, datetime]


class CalendarSync(ABC):
    """`token` is the stored Google refresh token. Raises InvalidCredential when access was revoked and
    CalendarUnavailable on other errors."""

    @abstractmethod
    def create_calendar(self, token: str, title: str) -> str: ...

    @abstractmethod
    def share(self, token: str, calendar_id: str, email: str) -> None:
        """Lets that Google account edit the calendar."""

    @abstractmethod
    def put(self, token: str, calendar_id: str, event_id: str, event: CalendarEvent) -> None:
        """Creates the event under our own id or replaces it."""

    @abstractmethod
    def delete(self, token: str, calendar_id: str, event_id: str) -> None:
        """An event that is already gone is no error."""

    @abstractmethod
    def busy(self, token: str, calendar_ids: list[str], start: datetime, end: datetime) -> dict[str, list[Span]]:
        """The time each calendar's events take between `start` and `end`, overlapping events merged."""

    @abstractmethod
    def events_between(self, token: str, calendar_id: str, start: datetime, end: datetime) -> dict[str, CalendarEvent]:
        """Opaque events overlapping the requested interval, keyed by Google event ID."""

    @abstractmethod
    def changes(
        self, token: str, calendar_id: str, sync_token: str | None
    ) -> tuple[dict[str, CalendarEvent | None], str]:
        """Events changed since `sync_token` (None or expired = all upcoming ones) and the next sync token. Event id →
        the event, None when it no longer takes time (deleted or marked free)."""

    @abstractmethod
    def watch(self, token: str, calendar_id: str, channel_id: str) -> datetime:
        """Asks Google to push the calendar's changes to OnTime under `channel_id`; returns the channel's expiry."""


class PersonalCalendar(ABC):
    @abstractmethod
    def personal_changes(
        self, token: str, calendar_id: str, sync_token: str | None
    ) -> tuple[dict[str, CalendarEvent | None], str, bool]:
        """Return changed events, the next token, and whether the result replaces the local snapshot."""

    @abstractmethod
    def personal_watch(self, token: str, calendar_id: str, channel_id: str) -> tuple[str, datetime]: ...

    @abstractmethod
    def stop_watch(self, token: str, channel_id: str, resource_id: str) -> None: ...

    @abstractmethod
    def put(self, token: str, calendar_id: str, event_id: str, event: CalendarEvent) -> None: ...

    @abstractmethod
    def delete(self, token: str, calendar_id: str, event_id: str) -> None: ...


class CredentialVault(ABC):
    @abstractmethod
    def seal(self, data: dict[str, Any]) -> bytes: ...

    @abstractmethod
    def open(self, blob: bytes) -> dict[str, Any]: ...


class CredentialConnector(ABC):
    """Connects one kind of account. Raises InvalidCredential with the reason in Russian."""

    @abstractmethod
    def connect(self, form: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """What the owner entered → (external id, secret to store). Also points the account's webhooks at OnTime."""

    @abstractmethod
    def test(self, secret: dict[str, Any]) -> None: ...


class OAuthConnector(CredentialConnector):
    """`connect({"code": ...})` takes the code returned to the OAuth callback."""

    @abstractmethod
    def authorize_url(self, state: str) -> str: ...


class CompanyRegistry(ABC):
    @abstractmethod
    def lookup(self, unp: str) -> CompanyInfo | None:
        """Raises RegistryUnavailable on network errors."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON object


@dataclass(frozen=True)
class LLMReply:
    text: str
    tool_calls: list[ToolCall]
    message: dict[str, Any]  # the assistant turn to send back verbatim (keeps provider extras like thought signatures)


class LLMClient(ABC):
    @abstractmethod
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply:
        """OpenAI chat-completions messages and function tools. Raises AssistantUnavailable on provider errors."""


class SpeechToText(ABC):
    @abstractmethod
    def transcribe(self, audio: bytes) -> str:
        """Russian speech in any container the browser records (webm/opus, mp4/aac) → text; "" for silence."""


class TextToSpeech(ABC):
    @abstractmethod
    def synthesize(self, text: str) -> bytes:
        """Russian text → audio a browser `<audio>` can play (mp3)."""


class TokenSigner(ABC):
    @abstractmethod
    def dumps(self, payload: dict[str, Any]) -> str: ...

    @abstractmethod
    def loads(self, token: str, max_age: int | None = None) -> dict[str, Any] | None:
        """Returns None for a tampered or expired token."""
