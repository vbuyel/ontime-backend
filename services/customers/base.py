"""Customer service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from typing import Any

from services.customers.models import Customer, CustomerCreate
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.base_service import BaseService


class AbstractCustomerService(BaseService):
    """Customer use cases. Implemented by ``services.customers.service.CustomerService``."""

    @abstractmethod
    def create(self, data: CustomerCreate, organization_id: str) -> Customer:
        """Add a client to *organization_id*'s client base."""

    @abstractmethod
    def get(self, item_id: str) -> Customer:
        """Global lookup — internal use only (notifications, booking validation)."""

    @abstractmethod
    def get_for_organization(self, organization_id: str, item_id: str) -> Customer:
        """Tenant-scoped lookup: 404 unless the customer is in the organization's base."""

    @abstractmethod
    def update(self, organization_id: str, item_id: str, changes: dict[str, Any]) -> Customer:
        """Edit a client of the organization (see the repository for the sharing rule)."""

    @abstractmethod
    def update_own_profile(self, customer_id: str, changes: dict[str, Any]) -> Customer:
        """A customer changes their own name (businesses cannot touch a shared profile)."""

    @abstractmethod
    def delete(self, organization_id: str, item_id: str) -> None:
        """Remove a client from the organization's base (erasing the profile if orphaned)."""

    @abstractmethod
    def ensure_linked(self, organization_id: str, customer_id: str) -> None:
        """Idempotently add an existing customer to an organization's client base."""

    @abstractmethod
    def list_for_organization(
        self,
        organization_id: str,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        phone: str | None = None,
        q: str | None = None,
    ) -> Page[Customer]:
        """Clients of the organization; ``phone`` is an exact match after E.164 normalisation."""
