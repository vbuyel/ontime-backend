"""Customer domain models."""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from .phone import normalize_phone


class CustomerCreate(BaseModel):
    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    phone: str = Field(min_length=7)
    email: str | None = None

    @field_validator("phone")
    @classmethod
    def _normalize_phone(cls, value: str) -> str:
        return normalize_phone(value)


class Customer(BaseModel):
    """Read model (no input validation, so legacy rows never break responses)."""

    id: str
    first_name: str
    last_name: str
    phone: str
    email: str | None = None
