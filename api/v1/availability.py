"""Availability API v1 endpoints."""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query

from api.dependencies import get_availability_service
from services.availability.models import Slot
from services.availability.service import AvailabilityService

router = APIRouter(prefix="/availability", tags=["availability"])


@router.get("", response_model=list[Slot])
def list_slots(
    service_id: uuid.UUID,
    day: date = Query(description="Calendar day in the organization's timezone"),
    service: AvailabilityService = Depends(get_availability_service),
) -> list[Slot]:
    """Free slots of a day; times carry the organization's UTC offset."""
    return service.slots(str(service_id), day)
