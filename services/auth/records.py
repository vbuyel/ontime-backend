"""Values returned by the user / token repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class UserRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID | None
    customer_id: uuid.UUID | None
    personnel_id: uuid.UUID | None
    email: str
    role: str
    is_active: bool
    last_login_at: datetime | None
    sessions_valid_after: datetime | None
    created_at: datetime
    #: Loaded only when the caller asks for it (login, password change).
    hashed_password: str | None = None

    def require_password(self) -> str:
        """The password hash; the record must have been loaded ``with_password``."""
        if self.hashed_password is None:
            raise LookupError("user record was loaded without the password hash")
        return self.hashed_password


@dataclass(frozen=True, kw_only=True)
class RefreshTokenRecord(BaseRecord):
    id: uuid.UUID
    user_id: uuid.UUID
    token_hash: str
    expires_at: datetime
    revoked: bool
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class PasswordResetTokenRecord(BaseRecord):
    id: uuid.UUID
    user_id: uuid.UUID
    token_hash: str
    expires_at: datetime
    used: bool
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class InvitationRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    email: str
    role: str
    personnel_id: uuid.UUID
    token_hash: str
    expires_at: datetime
    accepted_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class BusinessRegistration:
    """A new organization and its first ``admin``, created in one transaction."""

    user_id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    timezone: str
    email: str
    hashed_password: str
    address: dict[str, Any] | None = None
    legal_form: str | None = None
    unp: str | None = None
    legal_address: dict[str, Any] | None = None
    registration_date: date | None = None


@dataclass(frozen=True, kw_only=True)
class CustomerRegistration:
    """A global customer profile and its ``customer`` user, created in one transaction."""

    user_id: uuid.UUID
    customer_id: uuid.UUID
    first_name: str
    last_name: str
    phone: str
    email: str
    hashed_password: str


@dataclass(frozen=True, kw_only=True)
class NewToken:
    """A hashed one-time / refresh token of a user (the raw value is never stored)."""

    id: uuid.UUID
    user_id: uuid.UUID
    token_hash: str
    expires_at: datetime


@dataclass(frozen=True, kw_only=True)
class NewEmailChange(NewToken):
    new_email: str


@dataclass(frozen=True, kw_only=True)
class NewInvitation:
    id: uuid.UUID
    organization_id: uuid.UUID
    email: str
    personnel_id: uuid.UUID
    token_hash: str
    expires_at: datetime
