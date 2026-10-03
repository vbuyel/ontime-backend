"""Organization domain models."""
from __future__ import annotations

from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator

from services.shared.patch import PatchModel

SLOT_STEPS = (5, 10, 15, 20, 30, 60)


def validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("Unknown timezone") from None
    return value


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


class OrganizationUpdate(PatchModel):
    """``PATCH /organizations/me``: profile and booking settings (all optional)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = None
    slot_step_minutes: Literal[5, 10, 15, 20, 30, 60] | None = None
    min_lead_minutes: int | None = Field(default=None, ge=0, le=60 * 24 * 30)

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str | None) -> str | None:
        return validate_timezone(value) if value is not None else None


class OrganizationSettingsUpdate(BaseModel):
    """Booking settings an organization admin may change."""

    slot_step_minutes: Literal[5, 10, 15, 20, 30, 60] | None = None
    min_lead_minutes: int | None = Field(default=None, ge=0, le=60 * 24 * 30)
