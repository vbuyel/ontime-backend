"""Catalog domain models."""
from __future__ import annotations

from pydantic import BaseModel, Field

from services.shared.patch import PatchModel


class ServiceCreate(BaseModel):
    organization_id: str
    name: str = Field(min_length=1)
    duration_minutes: int = Field(default=60, gt=0)
    cost: float = Field(default=0.0, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)


class OfferedService(ServiceCreate):
    id: str
    version: int = 1
    active: bool = True


class ServiceUpdate(PatchModel):
    """``PATCH /services/{id}``. Changing ``cost`` or ``duration_minutes`` bumps ``version``."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    duration_minutes: int | None = Field(default=None, gt=0)
    cost: float | None = Field(default=None, ge=0)
    active: bool | None = None
