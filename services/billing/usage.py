"""Keeps the Stripe subscription quantities equal to the masters and services in use."""
from __future__ import annotations

import uuid

from services.exceptions import DomainError
from services.logging import get_logger
from services.payments.ports import PaymentGateway
from services.shared.usage_listener import UsageListener

from .base import AbstractStripePlan
from .repository import AbstractBillingRepository

log = get_logger(__name__)


class UsageSynchronizer(UsageListener):
    def __init__(
        self,
        store: AbstractBillingRepository,
        gateway: PaymentGateway,
        plan: AbstractStripePlan,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._plan = plan

    def usage_changed(self, organization_id: str) -> None:
        """Push the current master and service counts to Stripe. Safe to call twice."""
        org = uuid.UUID(organization_id)
        sub = self._store.get_subscription(org)
        if sub is None or not sub.stripe_subscription_id or not self._plan.ready():
            return
        quote = self._plan.quote(org)
        key = f"org-usage:{org}:{quote['personnel_count']}:{quote['service_count']}"
        try:
            self._gateway.sync_subscription_items(
                subscription_id=sub.stripe_subscription_id,
                items=self._plan.items(org),
                idempotency_key=key,
            )
        except DomainError:
            log.exception("billing.sync_failed", organization_id=organization_id)
