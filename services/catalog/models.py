"""Catalog domain models."""
from __future__ import annotations

from pydantic import BaseModel, Field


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
