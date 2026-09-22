"""Organization domain models."""
from __future__ import annotations

from pydantic import BaseModel, Field


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1)
    timezone: str = "UTC"


class Organization(OrganizationCreate):
    id: str
