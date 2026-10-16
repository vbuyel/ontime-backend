"""Port: the organization's plan caps how many masters and services it may have."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal

Billable = Literal["personnel", "service"]


class PlanLimits(ABC):
    """Asked before a master or a service is added (billing keeps the plan fixed)."""

    @abstractmethod
    def ensure_room(self, organization_id: str, kind: Billable) -> None:
        """Raise when the plan has no room for one more *kind*."""


class NoLimits(PlanLimits):
    """Null object: nothing is capped (tests, tools)."""

    def ensure_room(self, organization_id: str, kind: Billable) -> None:
        return None
