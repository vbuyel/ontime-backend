"""Customer domain models."""
from __future__ import annotations

from pydantic import BaseModel, Field


class CustomerCreate(BaseModel):
    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    phone: str = Field(min_length=7)
    email: str | None = None


class Customer(CustomerCreate):
    id: str
