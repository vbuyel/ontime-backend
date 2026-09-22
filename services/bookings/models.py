"""Booking domain models."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel


class BookingStatus(StrEnum):
    HELD = "held"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class BookingCreate(BaseModel):
    customer_id: str
    service_id: str
    personnel_id: str
    start: datetime


class Booking(BookingCreate):
    id: str
    organization_id: str
    end: datetime
    status: BookingStatus
