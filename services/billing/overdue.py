"""Daily overdue job (3.2): surcharges, warnings and, at the threshold, deletion."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from core.config import settings
from services.exceptions import DomainError
from services.logging import get_logger
from services.organizations.base import AbstractOrganizationService
from services.payments.money import money, to_minor
from services.payments.ports import PaymentGateway

from .base import AbstractAdminNotifier, AbstractOverdueProcessor
from .penalty import penalty_percentage
from .records import InvoiceRecord, SubscriptionRecord
from .repository import AbstractBillingRepository

log = get_logger(__name__)

# Days before deletion at which the admin is warned (7 / 3 / 1 day before).
WARN_BEFORE_DELETION = (7, 3, 1)


class OverdueProcessor(AbstractOverdueProcessor):
    def __init__(
        self,
        store: AbstractBillingRepository,
        gateway: PaymentGateway,
        organizations: AbstractOrganizationService,
        admins: AbstractAdminNotifier,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._orgs = organizations
        self._admins = admins

    def process_overdue(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        handled = 0
        for sub in self._store.list_past_due():
            try:
                self._process(sub, now)
                handled += 1
            except DomainError:
                log.exception("billing.overdue_failed", organization_id=str(sub.organization_id))
        return handled

    def _process(self, sub: SubscriptionRecord, now: datetime) -> None:
        days = max((now - (sub.past_due_since or now)).days, 0)
        if days >= settings.overdue_deletion_days:
            self._delete_organization(sub)
            return
        self._apply_penalty(sub, days)
        remaining = settings.overdue_deletion_days - days
        if remaining in WARN_BEFORE_DELETION:
            self._admins.notify_admins(
                sub.organization_id,
                "Your account will be deleted soon",
                "Unpaid subscription: all organization data will be deleted "
                f"in {remaining} day(s).",
                f"overdue-warn:{sub.organization_id}:{remaining}",
            )

    def _apply_penalty(self, sub: SubscriptionRecord, days: int) -> None:
        pct = penalty_percentage(days)
        invoice = self._store.latest_open_invoice(sub.organization_id)
        if invoice is None or pct <= invoice.penalty_percentage:
            return
        total_penalty = money(invoice.base_amount * pct / 100)
        self._charge_surcharge(sub, invoice, pct, total_penalty - invoice.penalty_amount)
        self._store.update_invoice(
            invoice.id,
            penalty_percentage=pct,
            penalty_amount=total_penalty,
            total_amount=money(invoice.base_amount + total_penalty),
        )
        self._admins.notify_admins(
            sub.organization_id,
            "Subscription payment overdue",
            _surcharge_message(pct, settings.overdue_deletion_days - days),
            f"overdue-pct:{sub.organization_id}:{pct}",
        )

    def _charge_surcharge(
        self, sub: SubscriptionRecord, invoice: InvoiceRecord, pct: int, delta: Decimal
    ) -> None:
        """A real Stripe invoice item; the idempotency key makes a re-run harmless."""
        if delta <= 0 or not sub.stripe_customer_id:
            return
        self._gateway.create_invoice_item(
            customer_id=sub.stripe_customer_id,
            amount_minor=to_minor(delta),
            currency=invoice.currency,
            description=f"Late payment surcharge {pct}%",
            idempotency_key=f"penalty:{invoice.id}:{pct}",
        )

    def _delete_organization(self, sub: SubscriptionRecord) -> None:
        org_id = sub.organization_id
        emails = self._store.admin_emails(org_id)
        if sub.stripe_subscription_id:
            self._gateway.cancel_subscription(sub.stripe_subscription_id)
        # Soft delete + anonymisation (4.1); financial records are archived (A.7).
        self._orgs.delete(str(org_id))
        self._store.update_subscription(org_id, status="canceled")
        for email in emails:
            self._admins.notify(
                email,
                "Your account was deleted",
                "Because the subscription stayed unpaid, the organization was deleted.",
                f"overdue-deleted:{org_id}:{email}",
                org_id,
            )
        log.info("billing.organization_deleted_overdue", organization_id=str(org_id))


def _surcharge_message(pct: int, days_left: int) -> str:
    return (
        f"Your subscription payment is overdue. A {pct}% surcharge has been applied. "
        f"Your data will be deleted in {days_left} days unless the invoice is paid."
    )
