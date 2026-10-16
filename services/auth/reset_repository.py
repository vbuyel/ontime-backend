"""Password reset token storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod

from services.auth.records import NewToken, PasswordResetTokenRecord
from services.shared.base_repository import BaseRepository


class AbstractResetTokenRepository(BaseRepository):
    """Password reset token storage.

    Implemented by ``database.repositories.reset_token.SqlResetTokenRepository``.
    """

    @abstractmethod
    def add_password_reset_token(self, new: NewToken) -> PasswordResetTokenRecord:
        ...

    @abstractmethod
    def get_password_reset_token(self, token_hash: str) -> PasswordResetTokenRecord | None:
        """A live token: unused and not expired."""

    @abstractmethod
    def mark_reset_token_used(self, token_id: uuid.UUID) -> bool:
        """Atomically consume the token; ``False`` if it was already used."""
