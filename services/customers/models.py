"""Customer domain models."""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from services.shared.patch import PatchModel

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


class CustomerUpdate(PatchModel):
    """``PATCH /customers/{id}``; ``email: null`` clears the address."""

    nullable_fields = frozenset({"email"})

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    phone: str | None = Field(default=None, min_length=7)
    email: str | None = Field(default=None, max_length=320)

    @field_validator("phone")
    @classmethod
    def _normalize_phone(cls, value: str | None) -> str | None:
        return normalize_phone(value) if value is not None else None


class CustomerSelfUpdate(PatchModel):
    """``PATCH /customers/me``: a customer changes their own name."""

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("first_name", "last_name")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        if not value:
            raise ValueError("Name cannot be blank")
        return value
