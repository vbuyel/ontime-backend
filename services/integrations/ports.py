"""Google Calendar API port and its errors."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any


class InvalidGrant(Exception):
    """The refresh token was revoked / expired: the user must reconnect."""


class GoogleApiError(Exception):
    """A transient or unexpected Google failure (the outbox retries it)."""


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_in: int
    scope: str = ""


class GoogleCalendarApi(ABC):
    @abstractmethod
    def exchange_code(self, code: str) -> TokenSet: ...

    @abstractmethod
    def refresh(self, refresh_token: str) -> TokenSet: ...

    # ``notify``: Google e-mails the event's guests (the master) about the change.
    @abstractmethod
    def insert_event(
        self, access_token: str, body: dict[str, Any], notify: bool = False
    ) -> bool:
        """``True`` created, ``False`` already exists."""

    @abstractmethod
    def patch_event(
        self, access_token: str, event_id: str, body: dict[str, Any], notify: bool = False
    ) -> bool:
        """``False`` when the event does not exist."""

    @abstractmethod
    def delete_event(self, access_token: str, event_id: str, notify: bool = False) -> None: ...

    @abstractmethod
    def list_events(
        self, access_token: str, time_min: datetime, time_max: datetime
    ) -> list[dict[str, Any]]:
        """Events overlapping ``[time_min, time_max)``. Titles stay inside this process."""
