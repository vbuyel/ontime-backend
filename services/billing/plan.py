"""Organization pricing in Stripe terms."""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from core.config import settings
from services.payments.ports import PaymentGateway

from .base import AbstractStripePlan
from .pricing import organization_quote
from .repository import AbstractBillingRepository


class StripePlan(AbstractStripePlan):
    def __init__(self, store: AbstractBillingRepository, gateway: PaymentGateway) -> None:
        self._store = store
        self._gateway = gateway

    def ready(self) -> bool:
        return bool(
            self._gateway.configured
            and settings.stripe_org_base_price_id
            and settings.stripe_org_personnel_price_id
            and settings.stripe_org_service_price_id
        )

    def quote(self, organization_id: uuid.UUID) -> dict[str, Decimal | int | str]:
        """The fixed plan's bill; administrator only until a plan is chosen."""
        sub = self._store.get_subscription(organization_id)
        personnel = sub.plan_personnel if sub else None
        services = sub.plan_services if sub else None
        return organization_quote(personnel or 0, services or 0)

    def items(self, organization_id: uuid.UUID) -> list[dict[str, Any]]:
        quote = self.quote(organization_id)
        items = [{"price_id": settings.stripe_org_base_price_id, "quantity": 1}]
        for price_id, count in (
            (settings.stripe_org_personnel_price_id, quote["personnel_count"]),
            (settings.stripe_org_service_price_id, quote["service_count"]),
        ):
            if count:
                items.append({"price_id": price_id, "quantity": count})
        return items
