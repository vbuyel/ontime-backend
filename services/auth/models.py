"""Authentication domain models."""
from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from services.customers.phone import normalize_phone
from services.organizations.models import Address, LegalForm

from .passwords import NormalizedEmail, Password

_UNP = re.compile(r"^\d{9}$")


def _full_address(value: Address) -> Address:
    if not (value.city and value.street and value.building):
        raise ValueError("Address must include city, street and building")
    return value


class BusinessRegister(BaseModel):
    """Self-service onboarding: creates an organization and its first admin."""

    organization_name: str = Field(min_length=1, max_length=200)
    timezone: str = "UTC"
    email: NormalizedEmail
    password: Password
    legal_form: LegalForm
    unp: str
    # Required for a legal entity; an individual entrepreneur (ИП) has none.
    legal_address: Address | None = None
    registration_date: date
    address: Address

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError("Unknown timezone") from None
        return value

    @field_validator("unp", mode="before")
    @classmethod
    def _valid_unp(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if not _UNP.fullmatch(value):
                raise ValueError("UNP must be 9 digits")
        return value

    @field_validator("registration_date")
    @classmethod
    def _past_registration(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("Registration date cannot be in the future")
        return value

    @field_validator("legal_address", "address")
    @classmethod
    def _complete_address(cls, value: Address | None) -> Address | None:
        return _full_address(value) if value is not None else None

    @model_validator(mode="after")
    def _legal_address_by_form(self) -> BusinessRegister:
        if self.legal_form == "individual":
            self.legal_address = None
        elif self.legal_address is None:
            raise ValueError("Legal address is required for a legal entity")
        return self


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


class UserUpdate(BaseModel):
    """``PATCH /auth/me``. Every change is confirmed with the current password.

    * ``new_password`` — replaced at once, all sessions are revoked;
    * ``email`` — NOT applied at once: a confirmation link goes to the new address
      and the change happens when it is opened.
    """

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(max_length=1024)
    email: NormalizedEmail | None = None
    new_password: Password | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> UserUpdate:
        if self.email is None and self.new_password is None:
            raise ValueError("Provide email and/or new_password")
        return self


class EmailChangeConfirm(BaseModel):
    token: str = Field(min_length=1)
