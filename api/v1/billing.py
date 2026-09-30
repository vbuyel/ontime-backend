"""Business Finance and Subscription API v1 endpoints."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

router = APIRouter(prefix="/billing", tags=["billing"])
security = HTTPBearer(auto_error=False)


class SubscriptionStatusResponse(BaseModel):
    """
    Business subscription and overdue penalty details.

    Platform rules:
    - Monthly subscription payment
    - Delay < 7 days: +20% penalty surcharge
    - Delay < 14 days: +40% penalty surcharge
    - Delay < 21 days: +60% penalty surcharge
    - Delay >= 28 days: All organization data is purged from the database.
    """
    organization_id: str
    monthly_fee: Decimal
    currency: str = "USD"
    due_date: str
    is_overdue: bool
    days_overdue: int
    penalty_percentage: int  # 0, 20, 40, or 60
    penalty_amount: Decimal
    total_due_amount: Decimal
    days_until_data_deletion: Optional[int]
    status: str  # "active", "overdue", "pending_deletion"


class InvoiceResponse(BaseModel):
    id: str
    organization_id: str
    billing_period: str
    base_amount: Decimal
    penalty_amount: Decimal
    total_amount: Decimal
    currency: str = "USD"
    status: str  # "paid", "pending", "overdue"
    due_date: str
    paid_at: Optional[str] = None


class PaymentMethodCreate(BaseModel):
    token: str
    provider: str = "stripe"


class InvoicePayRequest(BaseModel):
    payment_method_id: Optional[str] = None


@router.get("/subscription", response_model=SubscriptionStatusResponse)
def get_subscription_status(
    organization_id: Optional[str] = Query(default=None, description="Organization ID"),
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> SubscriptionStatusResponse:
    """
    Retrieve current subscription status, due dates, late fees (+20%, +40%, +60%),
    and countdown to 28-day data deletion.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.get("/invoices", response_model=list[InvoiceResponse])
def list_invoices(
    organization_id: Optional[str] = Query(default=None, description="Organization ID"),
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> list[InvoiceResponse]:
    """
    List monthly subscription invoices for the organization.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.post("/invoices/{invoice_id}/pay", response_model=InvoiceResponse)
def pay_invoice(
    invoice_id: str,
    data: Optional[InvoicePayRequest] = None,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> InvoiceResponse:
    """
    Pay a monthly subscription invoice including any accumulated overdue surcharges.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.post("/payment-method", status_code=201)
def set_payment_method(
    data: PaymentMethodCreate,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> dict[str, str]:
    """
    Set default auto-debit payment method for organization monthly billing.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.post("/system/process-overdue", status_code=200)
def process_overdue_and_purges() -> dict[str, str]:
    """
    Scheduled cron/system task:
    - Calculates late fees (<7d: +20%, <14d: +40%, <21d: +60%)
    - Hard deletes all data from the database for organizations overdue by 28+ days.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")
