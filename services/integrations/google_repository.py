"""Google Calendar token storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime
from typing import Any

from services.integrations.records import GoogleTokenRecord, GoogleUserRecord
from services.shared.base_repository import BaseRepository


class AbstractGoogleTokenRepository(BaseRepository):
    """Google Calendar token storage.

    Implemented by ``database.repositories.google.SqlGoogleTokenRepository``.
    """

    @abstractmethod
    def create_state(self, state: str, user_id: uuid.UUID, expires_at: datetime) -> None:
        ...

    @abstractmethod
    def consume_state(self, state: str) -> uuid.UUID | None:
        """One-time use: the state row is deleted whether or not it is still valid."""

    @abstractmethod
    def get_user(self, user_id: uuid.UUID) -> GoogleUserRecord | None:
        ...

    @abstractmethod
    def upsert_token(self, **fields: Any) -> GoogleTokenRecord:
        ...

    @abstractmethod
    def get_by_user(self, user_id: uuid.UUID) -> GoogleTokenRecord | None:
        ...

    @abstractmethod
    def get_personal(self, personnel_id: uuid.UUID) -> GoogleTokenRecord | None:
        """The master's own calendar. The business calendar (``personnel_id`` null) is not it."""

    @abstractmethod
    def list_for_booking(
        self, organization_id: uuid.UUID, personnel_id: uuid.UUID
    ) -> list[GoogleTokenRecord]:
        """A.12: the business calendar (admin, ``personnel_id IS NULL``) sees every master, a
        master's own calendar only that master's bookings."""

    @abstractmethod
    def update_access(
        self, token_id: uuid.UUID, access_encrypted: str, expires_at: datetime
    ) -> None: ...

    @abstractmethod
    def revoke(self, token_id: uuid.UUID) -> None: ...

    @abstractmethod
    def delete_by_user(self, user_id: uuid.UUID) -> bool: ...
