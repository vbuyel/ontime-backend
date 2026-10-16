"""Port: someone who must know when an organization's billable usage changed."""
from __future__ import annotations

from abc import ABC, abstractmethod


class UsageListener(ABC):
    """Told after masters or services were added / removed (billing keeps Stripe in step)."""

    @abstractmethod
    def usage_changed(self, organization_id: str) -> None: ...


class IgnoreUsage(UsageListener):
    """Null object: nobody listens (tests, tools)."""

    def usage_changed(self, organization_id: str) -> None:
        return None
