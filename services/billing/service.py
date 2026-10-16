"""Business billing as the admin sees it: status, invoices, payment method.

Subscription *status* is only ever changed by Stripe webhooks (``BillingWebhookConsumer``)
— never computed from the clock. ``OverdueProcessor`` only reacts to ``past_due``.
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from core.config import settings
from services.exceptions import ConflictError, NotFoundError
from services.payments.money import money
from services.payments.ports import PaymentGateway

from .base import AbstractBillingService, AbstractStripePlan
from .penalty import penalty_percentage
from .records import InvoiceRecord, SubscriptionRecord
from .repository import AbstractBillingRepository
from .stripe_status import parse_uuid


class BillingService(AbstractBillingService):
    def __init__(
        self,
        store: AbstractBillingRepository,
        gateway: PaymentGateway,
        plan: AbstractStripePlan,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._plan = plan

    def subscription_status(
        self, organization_id: str, now: datetime | None = None
    ) -> dict[str, Any]:
        org = parse_uuid(organization_id)
        sub = self._store.get_subscription(org)
        if sub is None:
            raise NotFoundError("No subscription for this organization")
        days = days_overdue(sub, now or datetime.now(UTC))
        return {
            "organization_id": organization_id,
            "status": sub.status,
            "tier": sub.tier,
            **self._plan.quote(org),
            "trial_end": sub.trial_end,
            "current_period_end": sub.current_period_end,
            **self._penalty(sub, days),
        }

    def _penalty(self, sub: SubscriptionRecord, days: int | None) -> dict[str, Any]:
        invoice = self._store.latest_open_invoice(sub.organization_id)
        pct = penalty_percentage(days) if days is not None else 0
        base = invoice.base_amount if invoice else Decimal("0.00")
        penalty = money(base * pct / 100) if invoice else Decimal("0.00")
        remaining = settings.overdue_deletion_days - (days or 0)
        return {
            "is_overdue": days is not None,
            "days_overdue": days or 0,
            "penalty_percentage": pct,
            "penalty_amount": penalty,
            "total_due_amount": money(base + penalty),
            "days_until_data_deletion": max(remaining, 0) if days is not None else None,
        }

    def list_invoices(self, organization_id: str) -> list[InvoiceRecord]:
        return self._store.list_invoices(parse_uuid(organization_id))

    def pay_invoice(self, organization_id: str, invoice_id: str) -> InvoiceRecord:
        org = parse_uuid(organization_id)
        invoice = self._store.get_invoice(org, parse_uuid(invoice_id, "Invoice not found"))
        if invoice is None:
            raise NotFoundError("Invoice not found")
        if invoice.status != "open":
            raise ConflictError("Only open invoices can be paid")
        info = self._gateway.pay_invoice(invoice.stripe_invoice_id)
        # The final status arrives with the invoice.paid webhook; we only reflect Stripe's answer.
        if info.status == "paid":
            self._store.update_invoice(invoice.id, status="paid", paid_at=datetime.now(UTC))
        refreshed = self._store.get_invoice(org, invoice.id)
        assert refreshed is not None
        return refreshed

    def add_payment_method_session(self, organization_id: str) -> str:
        sub = self._store.get_subscription(parse_uuid(organization_id))
        if sub is None or not sub.stripe_customer_id:
            raise ConflictError("Billing is not set up for this organization")
        return self._gateway.create_setup_checkout(
            customer_id=sub.stripe_customer_id,
            success_url=f"{settings.frontend_url}/billing?payment_method=saved",
            cancel_url=f"{settings.frontend_url}/billing",
            metadata={"organization_id": organization_id, "kind": "business_payment_method"},
        )


def days_overdue(sub: SubscriptionRecord, now: datetime) -> int | None:
    """Whole days since the payment failed; ``None`` while the subscription is in good standing."""
    since = sub.past_due_since
    if sub.status not in ("past_due", "unpaid") or since is None:
        return None
    return max((now - since).days, 0)
