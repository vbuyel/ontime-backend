"""Google OAuth token storage (tokens arrive here already encrypted)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.features import GoogleOAuthStateRow, GoogleOAuthTokenRow
from database.models.user import UserRow

from .base import BaseSqlRepository

_COLUMNS = (
    "id",
    "user_id",
    "organization_id",
    "personnel_id",
    "access_token_encrypted",
    "refresh_token_encrypted",
    "expires_at",
    "scopes",
    "revoked_at",
)


def _tok(row: GoogleOAuthTokenRow) -> dict:
    return {c: getattr(row, c) for c in _COLUMNS}


class SqlGoogleTokenRepository(BaseSqlRepository):
    def create_state(self, state: str, user_id: uuid.UUID, expires_at: datetime) -> None:
        with self._transaction() as s:
            s.execute(delete(GoogleOAuthStateRow).where(GoogleOAuthStateRow.expires_at < datetime.now(UTC)))
            s.add(GoogleOAuthStateRow(state=state, user_id=user_id, expires_at=expires_at))

    def consume_state(self, state: str) -> uuid.UUID | None:
        """One-time use: the state row is deleted whether or not it is still valid."""
        with self._transaction() as s:
            row = s.get(GoogleOAuthStateRow, state, with_for_update=True)
            if row is None:
                return None
            user_id, expires_at = row.user_id, row.expires_at
            s.delete(row)
            return user_id if expires_at > datetime.now(UTC) else None

    def get_user(self, user_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(UserRow, user_id)
            if row is None or not row.is_active:
                return None
            return {
                "id": row.id,
                "email": row.email,
                "role": row.role,
                "organization_id": row.organization_id,
                "personnel_id": row.personnel_id,
            }

    def upsert_token(self, **fields: Any) -> dict:
        fields.setdefault("id", uuid.uuid4())
        update_cols = {k: v for k, v in fields.items() if k not in ("id", "user_id")}
        update_cols["revoked_at"] = None
        with self._transaction() as s:
            s.execute(
                pg_insert(GoogleOAuthTokenRow)
                .values(**fields)
                .on_conflict_do_update(index_elements=["user_id"], set_=update_cols)
            )
            row = s.execute(
                select(GoogleOAuthTokenRow).where(GoogleOAuthTokenRow.user_id == fields["user_id"])
            ).scalar_one()
            return _tok(row)

    def get_by_user(self, user_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.execute(
                select(GoogleOAuthTokenRow).where(GoogleOAuthTokenRow.user_id == user_id)
            ).scalar_one_or_none()
            return _tok(row) if row else None

    def get_personal(self, personnel_id: uuid.UUID) -> dict | None:
        """The master's own calendar. The business calendar (``personnel_id`` null) is not it."""
        with self._session() as s:
            row = s.execute(
                select(GoogleOAuthTokenRow).where(
                    GoogleOAuthTokenRow.personnel_id == personnel_id,
                    GoogleOAuthTokenRow.revoked_at.is_(None),
                )
            ).scalar_one_or_none()
            return _tok(row) if row else None

    def list_for_booking(self, organization_id: uuid.UUID, personnel_id: uuid.UUID) -> list[dict]:
        """A.12: the business calendar (admin, ``personnel_id IS NULL``) sees every master, a
        master's own calendar only that master's bookings."""
        with self._session() as s:
            rows = s.execute(
                select(GoogleOAuthTokenRow).where(
                    GoogleOAuthTokenRow.organization_id == organization_id,
                    GoogleOAuthTokenRow.revoked_at.is_(None),
                    or_(
                        GoogleOAuthTokenRow.personnel_id.is_(None),
                        GoogleOAuthTokenRow.personnel_id == personnel_id,
                    ),
                )
            ).scalars()
            return [_tok(r) for r in rows]

    def update_access(self, token_id: uuid.UUID, access_encrypted: str, expires_at: datetime) -> None:
        with self._transaction() as s:
            row = s.get(GoogleOAuthTokenRow, token_id)
            if row is not None:
                row.access_token_encrypted = access_encrypted
                row.expires_at = expires_at

    def revoke(self, token_id: uuid.UUID) -> None:
        with self._transaction() as s:
            row = s.get(GoogleOAuthTokenRow, token_id)
            if row is not None and row.revoked_at is None:
                row.revoked_at = datetime.now(UTC)

    def delete_by_user(self, user_id: uuid.UUID) -> bool:
        with self._transaction() as s:
            result = s.execute(
                delete(GoogleOAuthTokenRow).where(GoogleOAuthTokenRow.user_id == user_id)
            )
            return (result.rowcount or 0) > 0  # type: ignore[attr-defined]
