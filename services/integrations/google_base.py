"""Abstract classes of the Google Calendar integration."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, TypeVar

from services.integrations.records import GoogleTokenRecord
from services.shared.base_service import BaseService

T = TypeVar("T")


class AbstractGoogleCalendarService(BaseService):
    """Connecting a user's Google Calendar (OAuth2, API process)."""

    @abstractmethod
    def connect_url(self, user_id: str, role: str) -> str: ...

    @abstractmethod
    def complete(self, code: str, state: str) -> None:
        """OAuth callback: the one-time ``state`` ties the grant to the user (CSRF)."""

    @abstractmethod
    def status(self, user_id: str) -> dict[str, Any]: ...

    @abstractmethod
    def disconnect(self, user_id: str) -> None: ...


class AbstractGoogleTokenKeeper(ABC):
    """Fresh access tokens for stored grants."""

    @abstractmethod
    def call(self, token: GoogleTokenRecord, action: Callable[[str], T]) -> T:
        """Run *action* with an access token; on a rejected token refresh once and retry.

        A revoked grant (``InvalidGrant``) disconnects the calendar, tells the user,
        and is re-raised.
        """
