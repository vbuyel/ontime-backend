"""User repository implementation."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update

from database.models.user import PasswordResetTokenRow, RefreshTokenRow, UserRow

from .base import BaseSqlRepository


class SqlUserRepository(BaseSqlRepository):
    """PostgreSQL repository for User aggregate root."""

    def add(
        self,
        user_id: uuid.UUID,
        organization_id: uuid.UUID,
        email: str,
        hashed_password: str,
        role: str = "staff",
    ) -> dict:
        row = UserRow(
            id=user_id,
            organization_id=organization_id,
            email=email,
            hashed_password=hashed_password,
            role=role,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return {
                "id": row.id,
                "organization_id": row.organization_id,
                "email": row.email,
                "role": row.role,
                "is_active": row.is_active,
                "created_at": row.created_at,
            }

    def get_by_id(self, user_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(UserRow, user_id)
            if row is None:
                return None
            return {
                "id": row.id,
                "organization_id": row.organization_id,
                "email": row.email,
                "role": row.role,
                "is_active": row.is_active,
                "last_login_at": row.last_login_at,
                "created_at": row.created_at,
            }

    def get_by_email(self, email: str) -> dict | None:
        with self._session() as s:
            stmt = select(UserRow).where(UserRow.email == email)
            row = s.execute(stmt).scalars().first()
            if row is None:
                return None
            return {
                "id": row.id,
                "organization_id": row.organization_id,
                "email": row.email,
                "hashed_password": row.hashed_password,
                "role": row.role,
                "is_active": row.is_active,
                "last_login_at": row.last_login_at,
                "created_at": row.created_at,
            }

    def update_last_login(self, user_id: uuid.UUID) -> None:
        with self._transaction() as s:
            row = s.get(UserRow, user_id)
            if row:
                row.last_login_at = datetime.now(UTC)

    def add_refresh_token(
        self, token_id: uuid.UUID, user_id: uuid.UUID, token_hash: str, expires_at: datetime
    ) -> dict:
        row = RefreshTokenRow(
            id=token_id,
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return {
                "id": row.id,
                "user_id": row.user_id,
                "token_hash": row.token_hash,
                "expires_at": row.expires_at,
                "revoked": row.revoked,
                "created_at": row.created_at,
            }

    def get_refresh_token(self, token_hash: str) -> dict | None:
        with self._session() as s:
            stmt = select(RefreshTokenRow).where(
                RefreshTokenRow.token_hash == token_hash,
                RefreshTokenRow.revoked.is_(False),
                RefreshTokenRow.expires_at > datetime.now(UTC),
            )
            row = s.execute(stmt).scalars().first()
            if row is None:
                return None
            return {
                "id": row.id,
                "user_id": row.user_id,
                "token_hash": row.token_hash,
                "expires_at": row.expires_at,
                "revoked": row.revoked,
                "created_at": row.created_at,
            }

    def revoke_user_tokens(self, user_id: uuid.UUID) -> None:
        with self._transaction() as s:
            stmt = (
                update(RefreshTokenRow)
                .where(
                    RefreshTokenRow.user_id == user_id,
                    RefreshTokenRow.revoked.is_(False),
                )
                .values(revoked=True)
            )
            s.execute(stmt)

    def add_password_reset_token(
        self, token_id: uuid.UUID, user_id: uuid.UUID, token_hash: str, expires_at: datetime
    ) -> dict:
        row = PasswordResetTokenRow(
            id=token_id,
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return {
                "id": row.id,
                "user_id": row.user_id,
                "token_hash": row.token_hash,
                "expires_at": row.expires_at,
                "used": row.used,
                "created_at": row.created_at,
            }

    def get_password_reset_token(self, token_hash: str) -> dict | None:
        with self._session() as s:
            stmt = select(PasswordResetTokenRow).where(
                PasswordResetTokenRow.token_hash == token_hash,
                PasswordResetTokenRow.used.is_(False),
                PasswordResetTokenRow.expires_at > datetime.now(UTC),
            )
            row = s.execute(stmt).scalars().first()
            if row is None:
                return None
            return {
                "id": row.id,
                "user_id": row.user_id,
                "token_hash": row.token_hash,
                "expires_at": row.expires_at,
                "used": row.used,
                "created_at": row.created_at,
            }

    def mark_reset_token_used(self, token_id: uuid.UUID) -> None:
        with self._transaction() as s:
            row = s.get(PasswordResetTokenRow, token_id)
            if row:
                row.used = True

    def update_password(self, user_id: uuid.UUID, hashed_password: str) -> None:
        with self._transaction() as s:
            row = s.get(UserRow, user_id)
            if row:
                row.hashed_password = hashed_password
