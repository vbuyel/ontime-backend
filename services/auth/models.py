"""Authentication domain models."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator

from services.customers.phone import normalize_phone

from .passwords import NormalizedEmail, Password


class BusinessRegister(BaseModel):
    """Self-service onboarding: creates an organization and its first admin."""

    organization_name: str = Field(min_length=1, max_length=200)
    timezone: str = "UTC"
    email: NormalizedEmail
    password: Password

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError("Unknown timezone") from None
        return value


class CustomerRegister(BaseModel):
    """Self-service registration of a marketplace customer (no organization)."""

    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    phone: str
    email: NormalizedEmail
    password: Password

    @field_validator("phone")
    @classmethod
    def _normalize_phone(cls, value: str) -> str:
        return normalize_phone(value)


class AcceptInvitation(BaseModel):
    token: str = Field(min_length=1)
    password: Password


class InvitationCreate(BaseModel):
    email: NormalizedEmail
    personnel_id: str


class InvitationResponse(BaseModel):
    id: str
    organization_id: str
    email: str
    personnel_id: str
    expires_at: datetime


class UserLogin(BaseModel):
    email: NormalizedEmail
    password: str = Field(max_length=1024)


class UserResponse(BaseModel):
    id: str
    email: str
    organization_id: str | None = None
    role: str
    customer_id: str | None = None
    personnel_id: str | None = None
    is_active: bool
    created_at: datetime


class CurrentUser(UserResponse):
    """Authenticated principal injected into endpoints by ``get_current_user``."""


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class TokenRefresh(BaseModel):
    refresh_token: str


class PasswordResetRequest(BaseModel):
    email: NormalizedEmail


class PasswordReset(BaseModel):
    token: str
    new_password: Password
