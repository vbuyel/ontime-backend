"""Booking API v1 endpoints.

Access rules (see docs/api.md):

* ``customer`` — books for and sees only their own bookings, may only cancel;
* ``staff`` — sees bookings of their own master profile, may only complete them
  or mark them ``no_show`` (both only once the appointment has started);
* ``admin`` — everything within their organization.

A booking outside the caller's scope is reported as 404 (never 403).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query

from api.dependencies import (
    get_booking_service,
    get_catalog_service,
    get_customer_service,
    get_payment_service,
    get_review_service,
)
from api.guards import ADMIN, CUSTOMER, STAFF, require_role, tenant_id
from services.auth.models import CurrentUser
from services.bookings.models import (
    Booking,
    BookingCancel,
    BookingCreate,
    BookingCreated,
    BookingReschedule,
    BookingStatus,
    CancelledBy,
    PaymentInstructions,
)
from services.bookings.service import BookingService
from services.catalog.service import CatalogService
from services.customers.service import CustomerService
from services.exceptions import NotFoundError, PermissionDeniedError, ValidationError
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from services.payments.service import PaymentService
from services.reviews.models import Review, ReviewCreate
from services.reviews.service import ReviewService

router = APIRouter(prefix="/bookings", tags=["bookings"])

# Which target statuses each role may request.
_ALLOWED_TRANSITIONS: dict[str, set[BookingStatus]] = {
    CUSTOMER: {BookingStatus.CANCELLED},
    STAFF: {BookingStatus.COMPLETED, BookingStatus.NO_SHOW},
    ADMIN: set(BookingStatus),
}


def _cancelled_by(user: CurrentUser) -> CancelledBy:
    return CancelledBy.CUSTOMER if user.role == CUSTOMER else CancelledBy.BUSINESS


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


@router.post("", response_model=BookingCreated, status_code=201)
def create_booking(
    data: BookingCreate,
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: BookingService = Depends(get_booking_service),
    catalog: CatalogService = Depends(get_catalog_service),
    customers: CustomerService = Depends(get_customer_service),
    payments: PaymentService = Depends(get_payment_service),
) -> BookingCreated:
    """Create a ``held`` booking and save a card. Nothing is charged yet.

    ``payment_type`` is ``on_site`` (platform fee only, service paid at the venue) or
    ``prepaid`` (service plus the platform fee). The response includes a SetupIntent
    and ``confirm_until_msk``, the clock time in Europe/Moscow by which an admin must
    confirm. The admin's confirm request is the one charge.
    """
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
    result = BookingCreated(**booking.model_dump())
    started = payments.start(booking.id)
    if started["client_secret"]:
        result.payment = PaymentInstructions(
            intent_type=str(started["intent_type"]), client_secret=started["client_secret"]
        )
        result.payment_status = "pending"
    return result


@router.get("/quote")
def quote_payment_scenario(
    service_amount: Decimal = Query(..., ge=0, description="Service cost"),
    scenario: str = Query(default="on_site", description="on_site (Scenario A) or prepaid (Scenario B)"),
    currency: str = Query(default="BYN"),
    payments: PaymentService = Depends(get_payment_service),
) -> dict:
    """Preview payment economics and split receiver parameters for Scenario A or B."""
    breakdown = payments.quote_breakdown(
        service_amount=service_amount,
        scenario=scenario,
        currency=currency,
    )
    return breakdown.model_dump()



@router.get("", response_model=Page[Booking])
def list_bookings(
    status: list[BookingStatus] | None = Query(default=None, description="Repeat to filter by several"),
    personnel_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
    from_: datetime | None = Query(default=None, alias="from", description="Start >= (with timezone)"),
    to: datetime | None = Query(default=None, description="Start < (with timezone)"),
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> Page[Booking]:
    """Bookings in calendar order (by start time), within the caller's scope.

    Filters: ``status`` (repeatable), ``personnel_id``, ``customer_id``, ``from`` / ``to``.
    A customer sees only their own bookings and a master only theirs: ``customer_id`` /
    ``personnel_id`` can only narrow the result further, never widen it.
    """
    pid = str(personnel_id) if personnel_id else None
    cid = str(customer_id) if customer_id else None
    if user.role == CUSTOMER:
        if cid is not None and cid != user.customer_id:
            return Page(items=[], next_cursor=None, limit=limit)
        return service.list_all(
            customer_id=user.customer_id, personnel_id=pid, cursor=cursor, limit=limit,
            statuses=status, starts_from=from_, starts_to=to,
        )
    org_id = tenant_id(user)
    if user.role == STAFF:
        if pid is not None and pid != user.personnel_id:
            return Page(items=[], next_cursor=None, limit=limit)
        return service.list_all(
            organization_id=org_id,
            personnel_id=user.personnel_id,
            customer_id=cid,
            cursor=cursor,
            limit=limit,
            statuses=status,
            starts_from=from_,
            starts_to=to,
        )
    return service.list_all(
        organization_id=org_id,
        personnel_id=pid,
        customer_id=cid,
        cursor=cursor,
        limit=limit,
        statuses=status,
        starts_from=from_,
        starts_to=to,
    )


@router.get("/{booking_id}", response_model=Booking)
def get_booking(
    booking_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    return _load_visible(service, user, str(booking_id))


@router.post("/{booking_id}/review", response_model=Review, status_code=201)
def review_booking(
    booking_id: uuid.UUID,
    data: ReviewCreate,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    service: BookingService = Depends(get_booking_service),
    reviews: ReviewService = Depends(get_review_service),
) -> Review:
    """Rate the master after a completed visit (customer, own booking only).

    404 for somebody else's booking, 422 unless the visit is ``completed`` and ended at most
    2 days ago, 409 for a second review. Reviews cannot be edited.
    """
    booking = _load_visible(service, user, str(booking_id))
    return reviews.create(booking, data)


@router.post("/{booking_id}/status/{status}", response_model=Booking)
def transition_booking(
    booking_id: uuid.UUID,
    status: BookingStatus,
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: BookingService = Depends(get_booking_service),
    payments: PaymentService = Depends(get_payment_service),
) -> Booking:
    _load_visible(service, user, str(booking_id))
    if status not in _ALLOWED_TRANSITIONS[user.role]:
        raise PermissionDeniedError("Insufficient permissions")
    if status == BookingStatus.CONFIRMED:
        # Admin only (staff and customers are rejected above). One charge, then confirmed.
        return payments.confirm(str(booking_id))
    return service.transition(str(booking_id), status, cancelled_by=_cancelled_by(user))


@router.post("/{booking_id}/cancel", response_model=Booking)
def cancel_booking(
    booking_id: uuid.UUID,
    data: BookingCancel | None = None,
    user: CurrentUser = Depends(require_role(CUSTOMER, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    """Cancel a booking (it is kept, with ``cancelled_at/by`` and the optional reason)."""
    _load_visible(service, user, str(booking_id))
    return service.cancel(
        str(booking_id), _cancelled_by(user), data.reason if data is not None else None
    )


@router.post("/{booking_id}/reschedule", response_model=Booking)
def reschedule_booking(
    booking_id: uuid.UUID,
    start: datetime | None = None,
    data: BookingReschedule | None = None,
    user: CurrentUser = Depends(require_role(CUSTOMER, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> Booking:
    when = start if start is not None else (data.start if data is not None else None)
    if when is None:
        raise ValidationError("start is required")
    _load_visible(service, user, str(booking_id))
    return service.reschedule(str(booking_id), when)


@router.delete("/{booking_id}", status_code=204)
def delete_booking(
    booking_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(CUSTOMER, ADMIN)),
    service: BookingService = Depends(get_booking_service),
) -> None:
    """Alias of ``POST /bookings/{id}/cancel``: bookings are never physically deleted."""
    _load_visible(service, user, str(booking_id))
    service.cancel(str(booking_id), _cancelled_by(user))
