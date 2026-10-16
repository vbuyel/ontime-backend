"""Business billing API: subscription, invoices, payment method, Stripe Connect.

Card data never reaches this backend: the payment method is added through Stripe Checkout
(setup mode), invoices are paid through Stripe. Subscription state comes from webhooks.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from api.dependencies import get_billing_service, get_connect_service
from api.guards import ADMIN, require_role, tenant_id
from services.auth.models import CurrentUser
from services.billing.base import AbstractBillingService, AbstractConnectService

router = APIRouter(prefix="/billing", tags=["billing"])


class SubscriptionStatusResponse(BaseModel):
    """Monthly bill is ``$20 + $5 × masters + $1 × services``.

    Overdue scale: 0-6 days +20 %, 7-13 +40 %, 14-27 +60 %, 28+ the organization is deleted.
    """

    organization_id: str
    status: str  # trialing | active | past_due | unpaid | canceled
    tier: str
    currency: str
    base_amount: Decimal
    personnel_count: int
    personnel_unit_amount: Decimal
    personnel_amount: Decimal
    service_count: int
    service_unit_amount: Decimal
    service_amount: Decimal
    monthly_amount: Decimal
    trial_end: datetime | None
    current_period_end: datetime | None
    is_overdue: bool
    days_overdue: int
    penalty_percentage: int
    penalty_amount: Decimal
    total_due_amount: Decimal
    days_until_data_deletion: int | None


class InvoiceResponse(BaseModel):
    id: uuid.UUID
    billing_period: str
    base_amount: Decimal
    penalty_percentage: int
    penalty_amount: Decimal
    total_amount: Decimal
    currency: str
    status: str
    due_date: datetime | None
    paid_at: datetime | None
    hosted_invoice_url: str | None


class UrlResponse(BaseModel):
    url: str


class ConnectStatus(BaseModel):
    connected: bool
    charges_enabled: bool
    payouts_enabled: bool


@router.get("/subscription", response_model=SubscriptionStatusResponse)
def get_subscription_status(
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractBillingService = Depends(get_billing_service),
) -> dict:
    return service.subscription_status(tenant_id(user))


@router.get("/invoices", response_model=list[InvoiceResponse])
def list_invoices(
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractBillingService = Depends(get_billing_service),
) -> list[InvoiceResponse]:
    invoices = service.list_invoices(tenant_id(user))
    return [InvoiceResponse.model_validate(invoice.to_dict()) for invoice in invoices]


@router.post("/invoices/{invoice_id}/pay", response_model=InvoiceResponse)
def pay_invoice(
    invoice_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractBillingService = Depends(get_billing_service),
) -> InvoiceResponse:
    """Pay an open invoice with the organization's default payment method (via Stripe)."""
    invoice = service.pay_invoice(tenant_id(user), invoice_id)
    return InvoiceResponse.model_validate(invoice.to_dict())


@router.post("/payment-method", response_model=UrlResponse, status_code=201)
def set_payment_method(
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractBillingService = Depends(get_billing_service),
) -> UrlResponse:
    """Returns a Stripe Checkout (setup mode) URL; redirect the admin there to add a card."""
    return UrlResponse(url=service.add_payment_method_session(tenant_id(user)))


@router.post("/connect/onboarding-link", response_model=UrlResponse)
def connect_onboarding_link(
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractConnectService = Depends(get_connect_service),
) -> UrlResponse:
    """Stripe Connect onboarding link. Online payments open once ``charges_enabled`` is true
    (set by the ``account.updated`` webhook)."""
    return UrlResponse(url=service.onboarding_link(tenant_id(user), user.email))


@router.get("/connect/status", response_model=ConnectStatus)
def connect_status(
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractConnectService = Depends(get_connect_service),
) -> dict:
    return service.connect_status(tenant_id(user))


@router.get("/pricing-rules")
def get_pricing_rules() -> dict:
    """Complete platform financial structure (organization subscriptions and client payment
    scenarios)."""
    from services.billing.pricing import pricing_manifest

    return pricing_manifest()
