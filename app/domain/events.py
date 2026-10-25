import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.domain.booking import ClientData, RecordData
from app.domain.ports import CalendarEvent

log = logging.getLogger(__name__)


class EventBus:
    def __init__(self) -> None:
        self._handlers: defaultdict[type, list[Callable[[Any], None]]] = defaultdict(list)

    def subscribe(self, event_type: type, handler: Callable[[Any], None]) -> None:
        self._handlers[event_type].append(handler)

    def publish(self, event: object) -> None:
        """Call after the DB commit. A failing handler is logged and never breaks the caller or other handlers."""
        for handler in self._handlers[type(event)]:
            try:
                handler(event)
            except Exception:
                log.exception("Handler %r failed on %r", handler, event)


@dataclass(frozen=True)
class RecordCreated:
    org_id: int
    record: RecordData


@dataclass(frozen=True)
class RecordChanged:
    org_id: int
    record: RecordData


@dataclass(frozen=True)
class RecordCancelled:
    org_id: int
    record: RecordData


@dataclass(frozen=True)
class RecordConfirmed:
    org_id: int
    record: RecordData


@dataclass(frozen=True)
class RecordDeclined:
    """The owner declined a new record or let `confirm_by` pass (`expired`); the record is gone."""

    org_id: int
    record: RecordData
    expired: bool = False


@dataclass(frozen=True)
class CalendarConflict:
    """A master's own Google event (or a record moved in Google) overlaps a record; the record is kept."""

    org_id: int
    event: CalendarEvent
    record: RecordData


@dataclass(frozen=True)
class TelegramMessage:
    """A client wrote to a bot. `history` is the chat so far, `client` the contact linked to the chat, if any."""

    org_id: int
    chat_id: int
    history: list[dict[str, str]]
    text: str
    client: ClientData | None


@dataclass(frozen=True)
class WebChatMessage:
    """A message in the booking page chat; the page sends the whole `history` with it."""

    org_id: int
    history: list[dict[str, str]]
    text: str


@dataclass(frozen=True)
class Tick:
    """Published every minute by the scheduler."""

    now: datetime
