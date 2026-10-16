"""Availability API v1 endpoints."""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query

from api.dependencies import get_availability_service
from services.availability.base import AbstractAvailabilityService
from services.availability.models import Slot

router = APIRouter(prefix="/availability", tags=["availability"])


@router.get("", response_model=list[Slot])
def list_slots(
    service_id: uuid.UUID,
    day: date = Query(description="Calendar day in the organization's timezone"),
    service: AbstractAvailabilityService = Depends(get_availability_service),
) -> list[Slot]:
    """Free slots of a day in the organization's timezone.

    Working hours, schedule exceptions, existing bookings, the past, ``min_lead_minutes``,
    and — when the master connected Google Calendar — that calendar's busy time are all
    applied here. Raw calendar events are not returned. A master without a calendar still
    gets slots. If their calendar is connected but Google cannot be read, that master is
    omitted for the day.
    """
    return service.slots(str(service_id), day)
