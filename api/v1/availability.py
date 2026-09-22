"""Availability API v1 endpoints."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query

from api.v1.dependencies import get_availability_service
from services.availability.models import Slot
from services.availability.service import AvailabilityService

router = APIRouter(prefix="/availability", tags=["availability"])


@router.get("", response_model=list[Slot])
def list_slots(
    service_id: str,
    day: date = Query(),
    service: AvailabilityService = Depends(get_availability_service),
) -> list[Slot]:
    return service.slots(service_id, day)
