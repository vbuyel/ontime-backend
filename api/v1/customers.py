"""Customer API v1 endpoints (the client base of the caller's organization)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_customer_service
from api.guards import ADMIN, STAFF, require_role, tenant_id
from services.auth.models import CurrentUser
from services.customers.models import Customer, CustomerCreate
from services.customers.service import CustomerService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/customers", tags=["customers"])


@router.post("", response_model=Customer, status_code=201)
def create_customer(
    data: CustomerCreate,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: CustomerService = Depends(get_customer_service),
) -> Customer:
    return service.create(data, organization_id=tenant_id(user))


@router.get("", response_model=Page[Customer])
def list_customers(
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: CustomerService = Depends(get_customer_service),
) -> Page[Customer]:
    return service.list_for_organization(tenant_id(user), cursor=cursor, limit=limit)


@router.get("/{customer_id}", response_model=Customer)
def get_customer(
    customer_id: str,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: CustomerService = Depends(get_customer_service),
) -> Customer:
    return service.get_for_organization(tenant_id(user), customer_id)


@router.delete("/{customer_id}", status_code=204)
def delete_customer(
    customer_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> None:
    """
    Delete customer profile (GDPR-compliant deletion or anonymization).

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")
