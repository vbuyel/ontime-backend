"""Business billing: trial/subscription lifecycle, invoices, overdue policy, Connect.

Subscription *status* is only ever changed by Stripe webhooks (``invoice.paid``,
``invoice.payment_failed``, ``customer.subscription.*``) — never computed from the clock.
The daily ``process_overdue`` job only reacts to a status that is already ``past_due``.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from core.config import settings
from services.exceptions import (
    ConflictError,
    DomainError,
    NotFoundError,
    PaymentRequiredError,
)
from services.logging import get_logger
from services.payments.money import money, to_minor
from services.payments.protocols import PaymentGateway
from services.shared.events import DomainEvent

from .penalty import penalty_percentage
from .pricing import organization_quote

if TYPE_CHECKING:
    from database.repositories.billing import SqlBillingRepository
    from services.notifications.service import NotificationService
    from services.organizations.service import OrganizationService

log = get_logger(__name__)

# Subscription statuses that restrict the business (A.10: functions are blocked).
BLOCKED_STATUSES = frozenset({"past_due", "unpaid", "canceled"})
_STRIPE_STATUS = {
    "trialing": "trialing",
    "active": "active",
    "past_due": "past_due",
    "unpaid": "unpaid",
    "canceled": "canceled",
    "incomplete": "past_due",
    "incomplete_expired": "canceled",
    "paused": "unpaid",
}
# Days before deletion at which the admin is warned (7 / 3 / 1 day before).
WARN_BEFORE_DELETION = (7, 3, 1)


def _from_ts(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value else None


class BillingService:
    def __init__(
        self,
        store: SqlBillingRepository,
        gateway: PaymentGateway,
        organizations: OrganizationService,
        notifications: NotificationService | None = None,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._orgs = organizations
        self._notifications = notifications

    # ------------------------------------------------------------------
    # Provisioning (organization.registered -> worker)
    # ------------------------------------------------------------------
    def provision(self, organization_id: uuid.UUID, email: str, name: str) -> dict:
        """Create the subscription (trial) of a new business. Idempotent."""
        existing = self._store.get_subscription(organization_id)
        if existing and (existing["stripe_subscription_id"] or not self._stripe_ready()):
            return existing

        now = datetime.now(UTC)
        fields: dict[str, Any] = {
            "organization_id": organization_id,
            "status": "trialing",
            # Kept for the existing column. Billing is per master and per service, not a seat cap.
            "included_personnel": 0,
            "trial_end": now + timedelta(days=settings.subscription_trial_days),
        }
        if self._stripe_ready():
            customer = self._gateway.create_customer(
                email=email,
                name=name,
                metadata={"organization_id": str(organization_id)},
                idempotency_key=f"org-customer:{organization_id}",
            )
            sub = self._gateway.create_subscription(
                customer_id=customer,
                items=self._stripe_items(organization_id),
                trial_days=settings.subscription_trial_days,
                metadata={"organization_id": str(organization_id), "kind": "business"},
                idempotency_key=f"org-subscription:{organization_id}",
            )
            fields.update(
                stripe_customer_id=customer,
                stripe_subscription_id=sub.id,
                status=_STRIPE_STATUS.get(sub.status, "trialing"),
                trial_end=sub.trial_end or fields["trial_end"],
                current_period_end=sub.current_period_end,
            )
        created = self._store.create_subscription(**fields)
        if created["stripe_subscription_id"] is None and "stripe_subscription_id" in fields:
            created = self._store.update_subscription(organization_id, **fields) or created
        return created

    def handle(self, event: DomainEvent) -> None:
        if event.name != "organization.registered":
            return
        self.provision(
            uuid.UUID(event.data["organization_id"]),
            event.data.get("email", ""),
            event.data.get("name", ""),
        )

    def _stripe_ready(self) -> bool:
        return bool(
            getattr(self._gateway, "configured", True)
            and settings.stripe_org_base_price_id
            and settings.stripe_org_personnel_price_id
            and settings.stripe_org_service_price_id
        )

    def quote(self, organization_id: uuid.UUID) -> dict[str, Decimal | int | str]:
        return organization_quote(
            self._store.count_personnel(organization_id),
            self._store.count_services(organization_id),
        )

    def sync_usage(self, organization_id: uuid.UUID) -> None:
        """Push the current master and service counts to Stripe. Safe to call twice."""
        sub = self._store.get_subscription(organization_id)
        if sub is None or not sub["stripe_subscription_id"] or not self._stripe_ready():
            return
        quote = self.quote(organization_id)
        try:
            self._gateway.sync_subscription_items(
                subscription_id=sub["stripe_subscription_id"],
                items=self._stripe_items(organization_id),
                idempotency_key=(
                    f"org-usage:{organization_id}:{quote['personnel_count']}:{quote['service_count']}"
                ),
            )
        except DomainError:
            log.exception("billing.sync_failed", organization_id=str(organization_id))

    def _stripe_items(self, organization_id: uuid.UUID) -> list[dict[str, Any]]:
        """Line items with quantity at least 1. A zero count omits that price."""
        quote = self.quote(organization_id)
        items = [{"price_id": settings.stripe_org_base_price_id, "quantity": 1}]
        if quote["personnel_count"]:
            items.append(
                {
                    "price_id": settings.stripe_org_personnel_price_id,
                    "quantity": quote["personnel_count"],
                }
            )
        if quote["service_count"]:
            items.append(
                {
                    "price_id": settings.stripe_org_service_price_id,
                    "quantity": quote["service_count"],
                }
            )
        return items

    # ------------------------------------------------------------------
    # Restrictions
    # ------------------------------------------------------------------
    def ensure_can_book(self, organization_id: uuid.UUID, payment_type: str = "none") -> None:
        """Veto new bookings while the subscription is overdue (A.10)."""
        sub = self._store.get_subscription(organization_id)
        if sub is not None and sub["status"] in BLOCKED_STATUSES:
            raise PaymentRequiredError(
                "The business subscription is overdue; new bookings are temporarily unavailable"
            )

    # ------------------------------------------------------------------
    # Read models for the API
    # ------------------------------------------------------------------
    def subscription_status(self, organization_id: str, now: datetime | None = None) -> dict:
        org = self._uuid(organization_id)
        sub = self._store.get_subscription(org)
        if sub is None:
            raise NotFoundError("No subscription for this organization")
        now = now or datetime.now(UTC)
        invoice = self._store.latest_open_invoice(org)
        overdue = sub["status"] in ("past_due", "unpaid") and sub["past_due_since"] is not None
        days = max((now - sub["past_due_since"]).days, 0) if overdue else 0
        pct = penalty_percentage(days) if overdue else 0
        base = invoice["base_amount"] if invoice else Decimal("0.00")
        penalty = money(base * pct / 100) if invoice else Decimal("0.00")
        quote = self.quote(org)
        return {
            "organization_id": organization_id,
            "status": sub["status"],
            "tier": sub["tier"],
            **quote,
            "trial_end": sub["trial_end"],
            "current_period_end": sub["current_period_end"],
            "is_overdue": overdue,
            "days_overdue": days,
            "penalty_percentage": pct,
            "penalty_amount": penalty,
            "total_due_amount": money(base + penalty),
            "days_until_data_deletion": (
                max(settings.overdue_deletion_days - days, 0) if overdue else None
            ),
        }

    def list_invoices(self, organization_id: str) -> list[dict]:
        return self._store.list_invoices(self._uuid(organization_id))

    def pay_invoice(self, organization_id: str, invoice_id: str) -> dict:
        org = self._uuid(organization_id)
        invoice = self._store.get_invoice(org, self._uuid(invoice_id, "Invoice not found"))
        if invoice is None:
            raise NotFoundError("Invoice not found")
        if invoice["status"] != "open":
            raise ConflictError("Only open invoices can be paid")
        info = self._gateway.pay_invoice(invoice["stripe_invoice_id"])
        # The final status arrives with the invoice.paid webhook; we only reflect Stripe's answer.
        if info.status == "paid":
            self._store.update_invoice(
                invoice["id"], status="paid", paid_at=datetime.now(UTC)
            )
        refreshed = self._store.get_invoice(org, invoice["id"])
        assert refreshed is not None
        return refreshed

    def add_payment_method_session(self, organization_id: str) -> str:
        """A Stripe Checkout (setup mode) URL: card data never touches this backend."""
        sub = self._store.get_subscription(self._uuid(organization_id))
        if sub is None or not sub["stripe_customer_id"]:
            raise ConflictError("Billing is not set up for this organization")
        return self._gateway.create_setup_checkout(
            customer_id=sub["stripe_customer_id"],
            success_url=f"{settings.frontend_url}/billing?payment_method=saved",
            cancel_url=f"{settings.frontend_url}/billing",
            metadata={"organization_id": organization_id, "kind": "business_payment_method"},
        )

    # ------------------------------------------------------------------
    # Stripe Connect (5.2)
    # ------------------------------------------------------------------
    def onboarding_link(self, organization_id: str, admin_email: str | None) -> str:
        org_id = self._uuid(organization_id)
        org = self._store.get_organization(org_id)
        if org is None:
            raise NotFoundError("Organization not found")
        account = org["stripe_account_id"]
        if not account:
            created = self._gateway.create_connect_account(
                email=admin_email,
                metadata={"organization_id": organization_id},
                idempotency_key=f"connect-account:{organization_id}",
            )
            account = self._store.set_stripe_account(org_id, created)
        return self._gateway.create_account_link(
            account_id=account,
            refresh_url=f"{settings.frontend_url}/billing/connect?refresh=1",
            return_url=f"{settings.frontend_url}/billing/connect?done=1",
        )

    def connect_status(self, organization_id: str) -> dict:
        org = self._store.get_organization(self._uuid(organization_id))
        if org is None:
            raise NotFoundError("Organization not found")
        return {
            "connected": bool(org["stripe_account_id"]),
            "charges_enabled": org["charges_enabled"],
            "payouts_enabled": org["payouts_enabled"],
        }

    def on_account_updated(self, account: dict[str, Any]) -> None:
        self._store.update_connect_status(
            account["id"],
            charges=bool(account.get("charges_enabled")),
            payouts=bool(account.get("payouts_enabled")),
        )

    # ------------------------------------------------------------------
    # Webhook mirrors
    # ------------------------------------------------------------------
    def on_subscription_event(self, obj: dict[str, Any]) -> None:
        sub = self._store.find_subscription(
            stripe_subscription_id=obj.get("id"), stripe_customer_id=obj.get("customer")
        )
        if sub is None:
            return
        status = _STRIPE_STATUS.get(obj.get("status", ""), sub["status"])
        fields: dict[str, Any] = {
            "status": status,
            "stripe_subscription_id": obj.get("id") or sub["stripe_subscription_id"],
        }
        period_end = obj.get("current_period_end")
        if period_end is None:
            items = (obj.get("items") or {}).get("data") or []
            period_end = items[0].get("current_period_end") if items else None
        if period_end:
            fields["current_period_end"] = _from_ts(period_end)
        if obj.get("trial_end"):
            fields["trial_end"] = _from_ts(obj["trial_end"])
        if status in ("trialing", "active"):
            fields["past_due_since"] = None
        elif status in ("past_due", "unpaid") and sub["past_due_since"] is None:
            fields["past_due_since"] = datetime.now(UTC)
        self._store.update_subscription(sub["organization_id"], **fields)

    def on_invoice_event(self, event_type: str, obj: dict[str, Any]) -> None:
        sub = self._store.find_subscription(stripe_customer_id=obj.get("customer"))
        if sub is None:
            return  # not a business invoice (e.g. a customer's AI subscription)
        total = money(Decimal(obj.get("amount_due", obj.get("total", 0))) / 100)
        period = ""
        if obj.get("period_start") and obj.get("period_end"):
            period = (
                f"{_from_ts(obj['period_start']):%Y-%m-%d}/{_from_ts(obj['period_end']):%Y-%m-%d}"
            )
        paid_at = (obj.get("status_transitions") or {}).get("paid_at")
        status = obj.get("status") or "open"
        if event_type == "invoice.paid":
            status = "paid"
        self._store.upsert_invoice(
            organization_id=sub["organization_id"],
            stripe_invoice_id=obj["id"],
            billing_period=period,
            base_amount=total,
            total_amount=total,
            currency=str(obj.get("currency", "usd")).upper(),
            status=status,
            due_date=_from_ts(obj.get("due_date")),
            paid_at=_from_ts(paid_at) if paid_at else (datetime.now(UTC) if status == "paid" else None),
            hosted_invoice_url=obj.get("hosted_invoice_url"),
        )
        if event_type == "invoice.paid":
            self._store.update_subscription(
                sub["organization_id"],
                status="active" if sub["status"] != "canceled" else "canceled",
                past_due_since=None,
            )
        elif event_type == "invoice.payment_failed":
            self._store.update_subscription(
                sub["organization_id"],
                status="past_due",
                past_due_since=sub["past_due_since"]
                or _from_ts(obj.get("due_date"))
                or datetime.now(UTC),
            )

    def on_setup_completed(self, session: dict[str, Any]) -> None:
        """Checkout (setup) finished: make the new card the default for invoices."""
        meta = session.get("metadata") or {}
        if meta.get("kind") != "business_payment_method":
            return
        if session.get("customer") and session.get("setup_intent"):
            self._gateway.set_default_from_setup_intent(
                session["customer"], session["setup_intent"]
            )

    # ------------------------------------------------------------------
    # Daily overdue job (3.2)
    # ------------------------------------------------------------------
    def process_overdue(self, now: datetime | None = None) -> int:
        """Apply penalties, send warnings, delete at the threshold. Idempotent per day."""
        now = now or datetime.now(UTC)
        handled = 0
        for sub in self._store.list_past_due():
            try:
                self._process_subscription(sub, now)
                handled += 1
            except DomainError:
                log.exception("billing.overdue_failed", organization_id=str(sub["organization_id"]))
        return handled

    def _process_subscription(self, sub: dict, now: datetime) -> None:
        org_id = sub["organization_id"]
        days = max((now - sub["past_due_since"]).days, 0)

        if days >= settings.overdue_deletion_days:
            self._delete_overdue_organization(sub)
            return

        pct = penalty_percentage(days)
        invoice = self._store.latest_open_invoice(org_id)
        if invoice is not None and pct > invoice["penalty_percentage"]:
            total_penalty = money(invoice["base_amount"] * pct / 100)
            delta = total_penalty - invoice["penalty_amount"]
            if delta > 0 and sub["stripe_customer_id"]:
                # A real Stripe invoice item (not local arithmetic); the idempotency key
                # makes a re-run of the job harmless.
                self._gateway.create_invoice_item(
                    customer_id=sub["stripe_customer_id"],
                    amount_minor=to_minor(delta),
                    currency=invoice["currency"],
                    description=f"Late payment surcharge {pct}%",
                    idempotency_key=f"penalty:{invoice['id']}:{pct}",
                )
            self._store.update_invoice(
                invoice["id"],
                penalty_percentage=pct,
                penalty_amount=total_penalty,
                total_amount=money(invoice["base_amount"] + total_penalty),
            )
            self._notify_admins(
                org_id,
                "Subscription payment overdue",
                f"Your subscription payment is overdue. A {pct}% surcharge has been applied. "
                f"Your data will be deleted in {settings.overdue_deletion_days - days} days "
                "unless the invoice is paid.",
                f"overdue-pct:{org_id}:{pct}",
            )

        remaining = settings.overdue_deletion_days - days
        if remaining in WARN_BEFORE_DELETION:
            self._notify_admins(
                org_id,
                "Your account will be deleted soon",
                f"Unpaid subscription: all organization data will be deleted in {remaining} day(s).",
                f"overdue-warn:{org_id}:{remaining}",
            )

    def _delete_overdue_organization(self, sub: dict) -> None:
        org_id = sub["organization_id"]
        emails = self._store.admin_emails(org_id)
        if sub["stripe_subscription_id"]:
            self._gateway.cancel_subscription(sub["stripe_subscription_id"])
        # Soft delete + anonymisation (4.1); financial records are archived (A.7).
        self._orgs.delete(str(org_id))
        self._store.update_subscription(org_id, status="canceled")
        for email in emails:
            self._queue(
                email,
                "Your account was deleted",
                "Because the subscription stayed unpaid, the organization was deleted.",
                f"overdue-deleted:{org_id}:{email}",
                org_id,
            )
        log.info("billing.organization_deleted_overdue", organization_id=str(org_id))

    # ------------------------------------------------------------------
    def _notify_admins(self, org_id: uuid.UUID, subject: str, message: str, dedupe: str) -> None:
        for email in self._store.admin_emails(org_id):
            self._queue(email, subject, message, f"{dedupe}:{email}", org_id)

    def _queue(
        self, email: str, subject: str, message: str, dedupe: str, org_id: uuid.UUID
    ) -> None:
        if self._notifications is not None:
            self._notifications.queue_notice(
                to_email=email,
                subject=subject,
                message=message,
                dedupe_key=dedupe,
                organization_id=org_id,
            )

    @staticmethod
    def _uuid(value: str, message: str = "Organization not found") -> uuid.UUID:
        try:
            return uuid.UUID(value)
        except ValueError:
            raise NotFoundError(message) from None
