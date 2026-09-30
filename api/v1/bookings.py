"""Booking API v1 endpoints."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_booking_service
from services.bookings.models import Booking, BookingCreate, BookingStatus
from services.bookings.service import BookingService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/bookings", tags=["bookings"])


@router.post("", response_model=Booking, status_code=201)
def create_booking(
    data: BookingCreate,
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    return service.create(data)


@router.get("", response_model=Page[Booking])
def list_bookings(
    organization_id: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: BookingService = Depends(get_booking_service),
) -> Page[Booking]:
    return service.list_all(
        organization_id=organization_id, cursor=cursor, limit=limit
    )


@router.get("/{booking_id}", response_model=Booking)
def get_booking(
    booking_id: str,
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    return service.get(booking_id)


@router.post("/{booking_id}/status/{status}", response_model=Booking)
def transition_booking(
    booking_id: str,
    status: BookingStatus,
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    return service.transition(booking_id, status)


@router.post("/{booking_id}/reschedule", response_model=Booking)
def reschedule_booking(
    booking_id: str,
    start: datetime,
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    return service.reschedule(booking_id, start)


@router.delete("/{booking_id}", status_code=204)
def delete_booking(booking_id: str) -> None:
    """
    Cancel / delete a booking.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")

