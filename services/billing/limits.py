"""Masters and services fit in the organization's fixed plan; the bill does not follow them."""
from __future__ import annotations

import uuid

from services.exceptions import ConflictError
from services.shared.plan_limits import Billable, PlanLimits

from .repository import AbstractBillingRepository

PLAN_NOT_CHOSEN = "Choose a plan on the billing page first"


def plan_full(limit: int, kind: Billable) -> str:
    noun = "masters" if kind == "personnel" else "services"
    return f"The plan allows {limit} {noun}; change the plan on the billing page"


class SubscriptionPlanLimits(PlanLimits):
    def __init__(self, store: AbstractBillingRepository) -> None:
        self._store = store

    def ensure_room(self, organization_id: str, kind: Billable) -> None:
        org = uuid.UUID(organization_id)
        sub = self._store.get_subscription(org)
        if sub is None:  # billing is not provisioned yet
            return
        limit = sub.plan_personnel if kind == "personnel" else sub.plan_services
        if limit is None:
            raise ConflictError(PLAN_NOT_CHOSEN)
        count = self._store.count_personnel if kind == "personnel" else self._store.count_services
        if count(org) >= limit:
            raise ConflictError(plan_full(limit, kind))
