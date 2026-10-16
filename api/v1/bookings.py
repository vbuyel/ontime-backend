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
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from api.dependencies import (
    get_booking_service,
    get_card_service,
    get_catalog_service,
    get_charge_service,
    get_customer_service,
    get_review_service,
)
from api.guards import ADMIN, CUSTOMER, STAFF, require_role, tenant_id
from services.auth.models import CurrentUser
from services.bookings.base import AbstractBookingService
from services.bookings.models import (
    Booking,
    BookingCancel,
    BookingCreate,
    BookingCreated,
    BookingQuery,
    BookingReschedule,
    BookingStatus,
    CancelledBy,
    PaymentInstructions,
)
from services.catalog.base import AbstractCatalogService
from services.customers.base import AbstractCustomerService
from services.exceptions import NotFoundError, PermissionDeniedError, ValidationError
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from services.payments.base import AbstractCardService, AbstractChargeService
from services.payments.scenario_plans import calculate_payment_breakdown
from services.reviews.base import AbstractReviewService
from services.reviews.models import Review, ReviewCreate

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


def _load_visible(service: AbstractBookingService, user: CurrentUser, booking_id: str) -> Booking:
    booking = service.get(booking_id)
    if not _is_visible(user, booking):
        raise NotFoundError("Booking not found")
    return booking




class BookingDesk:
    """What creating a booking needs (a FastAPI dependency class)."""

    def __init__(
        self,
        bookings: AbstractBookingService = Depends(get_booking_service),
        catalog: AbstractCatalogService = Depends(get_catalog_service),
        customers: AbstractCustomerService = Depends(get_customer_service),
        cards: AbstractCardService = Depends(get_card_service),
    ) -> None:
        self.bookings = bookings
        self.catalog = catalog
        self.customers = customers
        self.cards = cards

    def check_booker(self, user: CurrentUser, data: BookingCreate) -> None:
        """A customer books for themselves; staff for a client of their own base."""
        if user.role == CUSTOMER:
            if data.customer_id != user.customer_id:
                raise PermissionDeniedError("Customers can only book for themselves")
            return
        org_id = tenant_id(user)
        if self.catalog.get(data.service_id).organization_id != org_id:
            raise NotFoundError("Service not found")
        self.customers.get_for_organization(org_id, data.customer_id)

    def with_card_setup(self, booking: Booking) -> BookingCreated:
        result = BookingCreated(**booking.model_dump())
        started = self.cards.start(booking.id)
        if started["client_secret"]:
            result.payment = PaymentInstructions(
                intent_type=str(started["intent_type"]), client_secret=started["client_secret"]
            )
            result.payment_status = "pending"
        else:
            # Development mode waives card setup (payment_status=not_required in the store).
            result.payment_status = "not_required"
        return result


class BookingListParams(BaseModel):
    """Query parameters of ``GET /bookings``."""

    model_config = ConfigDict(populate_by_name=True)

    status: list[BookingStatus] | None = Field(default=None, description="Repeat for several")
    personnel_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None
    from_: datetime | None = Field(default=None, alias="from", description="Start >= (tz-aware)")
    to: datetime | None = Field(default=None, description="Start < (with timezone)")
    cursor: str | None = None
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)

    def query(self, **scope: Any) -> BookingQuery:
        filters: dict[str, Any] = {
            "personnel_id": str(self.personnel_id) if self.personnel_id else None,
            "customer_id": str(self.customer_id) if self.customer_id else None,
        }
        return BookingQuery(
            **(filters | scope), statuses=self.status, starts_from=self.from_, starts_to=self.to
        )


def _scoped(user: CurrentUser, params: BookingListParams) -> BookingQuery | None:
    """The caller's own scope; filters can only narrow it. ``None``: nothing is visible."""
    requested = params.query()
    if user.role == CUSTOMER:
        if requested.customer_id not in (None, user.customer_id):
            return None
        return params.query(customer_id=user.customer_id)
    org_id = tenant_id(user)
    if user.role == STAFF:
        if requested.personnel_id not in (None, user.personnel_id):
            return None
        return params.query(organization_id=org_id, personnel_id=user.personnel_id)
    return params.query(organization_id=org_id)


@router.post("", response_model=BookingCreated, status_code=201)
def create_booking(
    data: BookingCreate,
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    desk: BookingDesk = Depends(BookingDesk),
) -> BookingCreated:
    """Create a ``held`` booking and save a card. Nothing is charged yet.

    ``payment_type`` is ``on_site`` (platform fee only, service paid at the venue) or
    ``prepaid`` (service plus the platform fee). The response includes a SetupIntent
    and ``confirm_until_msk``, the clock time in Europe/Moscow by which an admin must
    confirm. The admin's confirm request is the one charge.
    """
    desk.check_booker(user, data)
    booking = desk.bookings.create(data)
    # A customer booking at a business becomes part of that business's client base.
    desk.customers.ensure_linked(booking.organization_id, booking.customer_id)
    return desk.with_card_setup(booking)


@router.get("/quote")
def quote_payment_scenario(
    service_amount: Decimal = Query(..., ge=0, description="Service cost"),
    scenario: str = Query(default="on_site", description="on_site (A) or prepaid (B)"),
    currency: str = Query(default="BYN"),
) -> dict[str, Any]:
    """Preview payment economics and split receiver parameters for Scenario A or B."""
    breakdown = calculate_payment_breakdown(
        service_amount=service_amount, scenario=scenario, currency=currency
    )
    return breakdown.model_dump()


@router.get("", response_model=Page[Booking])
def list_bookings(
    params: Annotated[BookingListParams, Query()],
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: AbstractBookingService = Depends(get_booking_service),
) -> Page[Booking]:
    """Bookings in calendar order (by start time), within the caller's scope.

    Filters: ``status`` (repeatable), ``personnel_id``, ``customer_id``, ``from`` / ``to``.
    A customer sees only their own bookings and a master only theirs: ``customer_id`` /
    ``personnel_id`` can only narrow the result further, never widen it.
    """
    query = _scoped(user, params)
    if query is None:
        return Page(items=[], next_cursor=None, limit=params.limit)
    return service.list_all(query, cursor=params.cursor, limit=params.limit)


@router.get("/{booking_id}", response_model=Booking)
def get_booking(
    booking_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(CUSTOMER, STAFF, ADMIN)),
    service: AbstractBookingService = Depends(get_booking_service),
) -> Booking:
    return _load_visible(service, user, str(booking_id))


@router.post("/{booking_id}/review", response_model=Review, status_code=201)
def review_booking(
    booking_id: uuid.UUID,
    data: ReviewCreate,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    service: AbstractBookingService = Depends(get_booking_service),
    reviews: AbstractReviewService = Depends(get_review_service),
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
    service: AbstractBookingService = Depends(get_booking_service),
    charges: AbstractChargeService = Depends(get_charge_service),
) -> Booking:
    _load_visible(service, user, str(booking_id))
    if status not in _ALLOWED_TRANSITIONS[user.role]:
        raise PermissionDeniedError("Insufficient permissions")
    if status == BookingStatus.CONFIRMED:
        # Admin only (staff and customers are rejected above). One charge, then confirmed.
        return charges.confirm(str(booking_id))
    return service.transition(str(booking_id), status, cancelled_by=_cancelled_by(user))


@router.post("/{booking_id}/cancel", response_model=Booking)
def cancel_booking(
    booking_id: uuid.UUID,
    data: BookingCancel | None = None,
    user: CurrentUser = Depends(require_role(CUSTOMER, ADMIN)),
    service: AbstractBookingService = Depends(get_booking_service),
) -> Booking:
    """Cancel a booking (it is kept, with ``cancelled_at/by`` and the optional reason)."""
    _load_visible(service, user, str(booking_id))
    reason = data.reason if data is not None else None
    return service.cancel(str(booking_id), _cancelled_by(user), reason)


@router.post("/{booking_id}/reschedule", response_model=Booking)
def reschedule_booking(
    booking_id: uuid.UUID,
    start: datetime | None = None,
    data: BookingReschedule | None = None,
    user: CurrentUser = Depends(require_role(CUSTOMER, ADMIN)),
    service: AbstractBookingService = Depends(get_booking_service),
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
    service: AbstractBookingService = Depends(get_booking_service),
) -> None:
    """Alias of ``POST /bookings/{id}/cancel``: bookings are never physically deleted."""
    _load_visible(service, user, str(booking_id))
    service.cancel(str(booking_id), _cancelled_by(user))
