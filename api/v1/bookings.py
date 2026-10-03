"""Booking API v1 endpoints.

Access rules (see docs/api.md):

* ``customer`` — books for and sees only their own bookings, may only cancel;
* ``staff`` — sees bookings of their own master profile, may only complete them;
* ``admin`` — everything within their organization.

A booking outside the caller's scope is reported as 404 (never 403).
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_booking_service, get_catalog_service, get_customer_service
from api.guards import ADMIN, CUSTOMER, STAFF, require_role, tenant_id
from services.auth.models import CurrentUser
from services.bookings.models import Booking, BookingCreate, BookingStatus
from services.bookings.service import BookingService
from services.catalog.service import CatalogService
from services.customers.service import CustomerService
from services.exceptions import NotFoundError, PermissionDeniedError
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/bookings", tags=["bookings"])

# Which target statuses each role may request.
_ALLOWED_TRANSITIONS: dict[str, set[BookingStatus]] = {
    CUSTOMER: {BookingStatus.CANCELLED},
    STAFF: {BookingStatus.COMPLETED},
    ADMIN: set(BookingStatus),
}


def _is_visible(user: CurrentUser, booking: Booking) -> bool:
    if user.role == CUSTOMER:
        return booking.customer_id == user.customer_id
    if booking.organization_id != user.organization_id:
        return False
    if user.role == STAFF:
        return booking.personnel_id == user.personnel_id
    return user.role == ADMIN


def _load_visible(service: BookingService, user: CurrentUser, booking_id: str) -> Booking:
    booking = service.get(booking_id)
    if not _is_visible(user, booking):
        raise NotFoundError("Booking not found")
    return booking


@router.post("", response_model=Booking, status_code=201)
def create_booking(
    data: BookingCreate,
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: BookingService = Depends(get_booking_service),
    catalog: CatalogService = Depends(get_catalog_service),
    customers: CustomerService = Depends(get_customer_service),
) -> Booking:
    if user.role == CUSTOMER:
        if data.customer_id != user.customer_id:
            raise PermissionDeniedError("Customers can only book for themselves")
    else:
        org_id = tenant_id(user)
        if catalog.get(data.service_id).organization_id != org_id:
            raise NotFoundError("Service not found")
        # The client must already be in this organization's client base.
        customers.get_for_organization(org_id, data.customer_id)

    booking = service.create(data)

    # A customer booking at a business becomes part of that business's client base.
    customers.ensure_linked(booking.organization_id, booking.customer_id)
    return booking


@router.get("", response_model=Page[Booking])
def list_bookings(
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> Page[Booking]:
    if user.role == CUSTOMER:
        return service.list_all(customer_id=user.customer_id, cursor=cursor, limit=limit)
    org_id = tenant_id(user)
    if user.role == STAFF:
        return service.list_all(
            organization_id=org_id, personnel_id=user.personnel_id, cursor=cursor, limit=limit
        )
    return service.list_all(organization_id=org_id, cursor=cursor, limit=limit)


@router.get("/{booking_id}", response_model=Booking)
def get_booking(
    booking_id: str,
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    return _load_visible(service, user, booking_id)


@router.post("/{booking_id}/status/{status}", response_model=Booking)
def transition_booking(
    booking_id: str,
    status: BookingStatus,
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    _load_visible(service, user, booking_id)
    if status not in _ALLOWED_TRANSITIONS[user.role]:
        raise PermissionDeniedError("Insufficient permissions")
    return service.transition(booking_id, status)


@router.post("/{booking_id}/reschedule", response_model=Booking)
def reschedule_booking(
    booking_id: str,
    start: datetime,
    user: CurrentUser = Depends(require_role(CUSTOMER, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    _load_visible(service, user, booking_id)
    return service.reschedule(booking_id, start)


@router.delete("/{booking_id}", status_code=204)
def delete_booking(
    booking_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> None:
    """
    Cancel / delete a booking.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")
