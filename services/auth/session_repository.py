"""Session (refresh token) storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import timedelta

from services.auth.records import NewToken, RefreshTokenRecord
from services.shared.base_repository import BaseRepository


class AbstractSessionRepository(BaseRepository):
    """Session (refresh token) storage.

    Implemented by ``database.repositories.session.SqlSessionRepository``.
    """

    @abstractmethod
    def add_refresh_token(self, new: NewToken) -> RefreshTokenRecord:
        ...

    @abstractmethod
    def get_refresh_token(self, token_hash: str) -> RefreshTokenRecord | None:
        """Return the row regardless of revoked/expired state (reuse detection needs it)."""

    @abstractmethod
    def revoke_refresh_token(self, token_id: uuid.UUID) -> bool:
        """Atomically revoke one token. Returns False if it was already revoked."""

    @abstractmethod
    def revoke_user_tokens(self, user_id: uuid.UUID) -> None:
        """Revoke every refresh token and cut off the access tokens issued so far."""

    @abstractmethod
    def purge_expired_tokens(self, grace: timedelta = timedelta(days=1)) -> dict[str, int]:
        """Delete dead tokens; returns counts per table."""
