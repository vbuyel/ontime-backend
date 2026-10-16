"""Organization domain models."""
from __future__ import annotations

import re
from datetime import date
from typing import ClassVar, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

from services.shared.patch import PatchModel

SLOT_STEPS = (5, 10, 15, 20, 30, 60)
LegalForm = Literal["individual", "legal_entity"]
_COUNTRY = re.compile(r"^[A-Z]{2}$")


def validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("Unknown timezone") from None
    return value


def _blank(value: object) -> object:
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    return stripped or None


class Address(BaseModel):
    """A street address. ``formatted`` is the line shown on screen."""

    country: str = Field(min_length=2, max_length=2)
    region: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    street: str | None = Field(default=None, max_length=200)
    building: str | None = Field(default=None, max_length=40)
    apartment: str | None = Field(default=None, max_length=40)
    postal_code: str | None = Field(default=None, max_length=20)
    formatted: str = Field(default="", max_length=400)

    @field_validator("country", mode="before")
    @classmethod
    def _country(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("country must be an ISO 3166-1 alpha-2 code")
        code = value.strip().upper()
        if not _COUNTRY.fullmatch(code):
            raise ValueError("country must be an ISO 3166-1 alpha-2 code")
        return code

    @field_validator(
        "region", "city", "street", "building", "apartment", "postal_code", mode="before"
    )
    @classmethod
    def _optional(cls, value: object) -> object:
        return _blank(value)

    @model_validator(mode="after")
    def _fill_formatted(self) -> Address:
        if not self.formatted.strip():
            parts = [
                part
                for part in (
                    self.street,
                    self.building,
                    self.apartment,
                    self.city,
                    self.region,
                    self.postal_code,
                )
                if part
            ]
            self.formatted = ", ".join(parts)
        else:
            self.formatted = self.formatted.strip()
        return self


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1)
    timezone: str = "UTC"

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        return validate_timezone(value)


class Organization(OrganizationCreate):
    id: str
    slot_step_minutes: int = 15
    min_lead_minutes: int = 0
    address: Address | None = None
    legal_form: LegalForm | None = None
    unp: str | None = None
    legal_address: Address | None = None
    registration_date: date | None = None


class OrganizationUpdate(PatchModel):
    """``PATCH /organizations/me``: profile, booking settings, and address (all optional)."""

    nullable_fields: ClassVar[frozenset[str]] = frozenset({"address"})

    name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = None
    slot_step_minutes: Literal[5, 10, 15, 20, 30, 60] | None = None
    min_lead_minutes: int | None = Field(default=None, ge=0, le=60 * 24 * 30)
    address: Address | None = None

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str | None) -> str | None:
        return validate_timezone(value) if value is not None else None


class OrganizationSettingsUpdate(BaseModel):
    """Booking settings an organization admin may change."""

    slot_step_minutes: Literal[5, 10, 15, 20, 30, 60] | None = None
    min_lead_minutes: int | None = Field(default=None, ge=0, le=60 * 24 * 30)
