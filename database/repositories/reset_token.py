"""Password reset tokens (single use)."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update

from database.models.user import PasswordResetTokenRow
from services.auth.records import NewToken, PasswordResetTokenRecord
from services.auth.reset_repository import AbstractResetTokenRepository

from .base import BaseSqlRepository, to_record


class SqlResetTokenRepository(BaseSqlRepository, AbstractResetTokenRepository):
    def add_password_reset_token(self, new: NewToken) -> PasswordResetTokenRecord:
        row = PasswordResetTokenRow(**dataclasses.asdict(new))
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return to_record(PasswordResetTokenRecord, row)

    def get_password_reset_token(self, token_hash: str) -> PasswordResetTokenRecord | None:
        """A live token: unused and not expired."""
        stmt = select(PasswordResetTokenRow).where(
            PasswordResetTokenRow.token_hash == token_hash,
            PasswordResetTokenRow.used.is_(False),
            PasswordResetTokenRow.expires_at > datetime.now(UTC),
        )
        with self._session() as s:
            row = s.execute(stmt).scalars().first()
            return to_record(PasswordResetTokenRecord, row) if row is not None else None

    def mark_reset_token_used(self, token_id: uuid.UUID) -> bool:
        """Atomically consume the token; ``False`` if it was already used."""
        stmt = (
            update(PasswordResetTokenRow)
            .where(PasswordResetTokenRow.id == token_id, PasswordResetTokenRow.used.is_(False))
            .values(used=True)
            .returning(PasswordResetTokenRow.id)
        )
        with self._transaction() as s:
            return s.execute(stmt).first() is not None
