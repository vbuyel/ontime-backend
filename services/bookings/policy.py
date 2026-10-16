"""Booking policies combined into one (Composite)."""
from __future__ import annotations

import uuid
from collections.abc import Sequence

from .ports import AbstractBookingPolicy


class CompositeBookingPolicy(AbstractBookingPolicy):
    """Runs every policy in order; the first veto wins."""

    def __init__(self, policies: Sequence[AbstractBookingPolicy] = ()) -> None:
        self._policies = list(policies)

    def check(self, organization_id: uuid.UUID, payment_type: str) -> None:
        for policy in self._policies:
            policy.check(organization_id, payment_type)
