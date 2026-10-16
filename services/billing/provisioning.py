"""Trial subscription of a newly registered business (``organization.registered``)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from core.config import settings
from services.payments.ports import PaymentGateway
from services.shared.events import DomainEvent

from .base import AbstractStripePlan, AbstractSubscriptionProvisioner
from .records import SubscriptionRecord
from .repository import AbstractBillingRepository
from .stripe_status import STRIPE_STATUS


class SubscriptionProvisioner(AbstractSubscriptionProvisioner):
    events = ("organization.registered",)

    def __init__(
        self,
        store: AbstractBillingRepository,
        gateway: PaymentGateway,
        plan: AbstractStripePlan,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._plan = plan

    def handle(self, event: DomainEvent) -> None:
        if event.name != "organization.registered":
            return
        self.provision(
            uuid.UUID(event.data["organization_id"]),
            event.data.get("email", ""),
            event.data.get("name", ""),
        )

    def provision(self, organization_id: uuid.UUID, email: str, name: str) -> SubscriptionRecord:
        existing = self._store.get_subscription(organization_id)
        if existing and (existing.stripe_subscription_id or not self._plan.ready()):
            return existing
        fields = _trial_fields(organization_id)
        if self._plan.ready():
            fields.update(self._stripe_subscription(organization_id, email, name, fields))
        created = self._store.create_subscription(**fields)
        if created.stripe_subscription_id is None and "stripe_subscription_id" in fields:
            created = self._store.update_subscription(organization_id, **fields) or created
        return created

    def _stripe_subscription(
        self, organization_id: uuid.UUID, email: str, name: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        customer = self._customer(organization_id, email, name)
        sub = self._gateway.create_subscription(
            customer_id=customer,
            items=self._plan.items(organization_id),
            trial_days=settings.subscription_trial_days,
            metadata={"organization_id": str(organization_id), "kind": "business"},
            idempotency_key=f"org-subscription:{organization_id}",
        )
        return {
            "stripe_customer_id": customer,
            "stripe_subscription_id": sub.id,
            "status": STRIPE_STATUS.get(sub.status, "trialing"),
            "trial_end": sub.trial_end or fields["trial_end"],
            "current_period_end": sub.current_period_end,
        }


    def _customer(self, organization_id: uuid.UUID, email: str, name: str) -> str:
        return self._gateway.create_customer(
            email=email,
            name=name,
            metadata={"organization_id": str(organization_id)},
            idempotency_key=f"org-customer:{organization_id}",
        )

def _trial_fields(organization_id: uuid.UUID) -> dict[str, Any]:
    trial_end = datetime.now(UTC) + timedelta(days=settings.subscription_trial_days)
    return {
        "organization_id": organization_id,
        "status": "trialing",
        # Kept for the existing column. Billing is per master and per service, not a seat cap.
        "included_personnel": 0,
        "trial_end": trial_end,
    }
