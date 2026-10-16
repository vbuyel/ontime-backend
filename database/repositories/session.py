"""Refresh tokens (sessions) and token housekeeping."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from database.models.user import (
    EmailChangeTokenRow,
    PasswordResetTokenRow,
    RefreshTokenRow,
    UserRow,
)
from services.auth.records import NewToken, RefreshTokenRecord
from services.auth.session_repository import AbstractSessionRepository

from .base import BaseSqlRepository, to_record


class SqlSessionRepository(BaseSqlRepository, AbstractSessionRepository):
    def add_refresh_token(self, new: NewToken) -> RefreshTokenRecord:
        row = RefreshTokenRow(**dataclasses.asdict(new))
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return to_record(RefreshTokenRecord, row)

    def get_refresh_token(self, token_hash: str) -> RefreshTokenRecord | None:
        """Return the row regardless of revoked/expired state (reuse detection needs it)."""
        stmt = select(RefreshTokenRow).where(RefreshTokenRow.token_hash == token_hash)
        with self._session() as s:
            row = s.execute(stmt).scalars().first()
            return to_record(RefreshTokenRecord, row) if row is not None else None

    def revoke_refresh_token(self, token_id: uuid.UUID) -> bool:
        """Atomically revoke one token. Returns False if it was already revoked."""
        stmt = (
            update(RefreshTokenRow)
            .where(RefreshTokenRow.id == token_id, RefreshTokenRow.revoked.is_(False))
            .values(revoked=True)
            .returning(RefreshTokenRow.id)
        )
        with self._transaction() as s:
            return s.execute(stmt).first() is not None

    def revoke_user_tokens(self, user_id: uuid.UUID) -> None:
        """Revoke every refresh token and cut off the access tokens issued so far."""
        with self._transaction() as s:
            s.execute(
                update(UserRow)
                .where(UserRow.id == user_id)
                .values(sessions_valid_after=datetime.now(UTC))
            )
            s.execute(
                update(RefreshTokenRow)
                .where(RefreshTokenRow.user_id == user_id, RefreshTokenRow.revoked.is_(False))
                .values(revoked=True)
            )

    def purge_expired_tokens(self, grace: timedelta = timedelta(days=1)) -> dict[str, int]:
        """Delete dead tokens; returns counts per table.

        Refresh tokens are kept until ``expires_at`` even when revoked — a revoked
        token that is replayed is how theft is detected (reuse detection) — and only
        then removed after *grace*. One-time tokens go at once when used.
        """
        cutoff = datetime.now(UTC) - grace
        with self._transaction() as s:
            return {
                "refresh_tokens": _deleted(s, RefreshTokenRow, RefreshTokenRow.expires_at < cutoff),
                "password_reset_tokens": _deleted_one_time(s, PasswordResetTokenRow, cutoff),
                "email_change_tokens": _deleted_one_time(s, EmailChangeTokenRow, cutoff),
            }


def _deleted(s: Session, model: Any, condition: Any) -> int:
    result = s.execute(delete(model).where(condition))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def _deleted_one_time(s: Session, model: Any, cutoff: datetime) -> int:
    return _deleted(s, model, or_(model.expires_at < cutoff, model.used.is_(True)))
