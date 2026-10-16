"""Customer API v1 endpoints (the client base of the caller's organization)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.dependencies import get_customer_service
from api.guards import ADMIN, CUSTOMER, STAFF, require_role, tenant_id
from services.auth.models import CurrentUser
from services.customers.base import AbstractCustomerService
from services.customers.models import Customer, CustomerCreate, CustomerSelfUpdate, CustomerUpdate
from services.exceptions import PermissionDeniedError
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/customers", tags=["customers"])


@router.post("", response_model=Customer, status_code=201)
def create_customer(
    data: CustomerCreate,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: AbstractCustomerService = Depends(get_customer_service),
) -> Customer:
    return service.create(data, organization_id=tenant_id(user))


@router.get("", response_model=Page[Customer])
def list_customers(
    phone: str | None = Query(default=None, description="Exact phone (any format, normalised)"),
    q: str | None = Query(default=None, max_length=100, description="Name / e-mail substring"),
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: AbstractCustomerService = Depends(get_customer_service),
) -> Page[Customer]:
    """Clients of the caller's organization. ``phone`` is an exact match after E.164
    normalisation; ``q`` matches every word against first name, last name or e-mail."""
    return service.list_for_organization(
        tenant_id(user), cursor=cursor, limit=limit, phone=phone, q=q
    )


def _own_customer_id(user: CurrentUser) -> str:
    if user.customer_id is None:
        raise PermissionDeniedError("Insufficient permissions")
    return user.customer_id


# ``/me`` must be declared before ``/{customer_id}`` or it would be read as an id.
@router.get("/me", response_model=Customer)
def get_my_profile(
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    service: AbstractCustomerService = Depends(get_customer_service),
) -> Customer:
    """The signed-in customer's own profile."""
    return service.get(_own_customer_id(user))


@router.patch("/me", response_model=Customer)
def update_my_profile(
    data: CustomerSelfUpdate,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    service: AbstractCustomerService = Depends(get_customer_service),
) -> Customer:
    """Change your own first / last name. Businesses see the new name straight away."""
    return service.update_own_profile(_own_customer_id(user), data.changes())


@router.get("/{customer_id}", response_model=Customer)
def get_customer(
    customer_id: str,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: AbstractCustomerService = Depends(get_customer_service),
) -> Customer:
    return service.get_for_organization(tenant_id(user), customer_id)


@router.patch("/{customer_id}", response_model=Customer)
def update_customer(
    customer_id: str,
    data: CustomerUpdate,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: AbstractCustomerService = Depends(get_customer_service),
) -> Customer:
    """Partial update (``email: null`` clears it).

    409 if the phone is taken, or if the client has their own account / is also a client
    of another business — a shared profile is edited by the client only.
    """
    return service.update(tenant_id(user), customer_id, data.changes())


@router.delete("/{customer_id}", status_code=204)
def delete_customer(
    customer_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractCustomerService = Depends(get_customer_service),
) -> None:
    """Remove a client from the organization's base.

    409 while the client has active bookings. A profile used by nobody else is erased
    (GDPR) and its phone number is freed; a shared one just leaves this business.
    """
    service.delete(tenant_id(user), customer_id)
