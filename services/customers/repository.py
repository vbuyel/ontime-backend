"""Customer storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime
from typing import Any

from services.customers.records import CustomerRecord
from services.pagination import DEFAULT_LIMIT
from services.shared.base_repository import BaseRepository


class AbstractCustomerRepository(BaseRepository):
    """Customer storage.

    Implemented by ``database.repositories.customer.SqlCustomerRepository``.
    """

    @abstractmethod
    def add(
        self,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str | None,
    ) -> CustomerRecord:
        ...

    @abstractmethod
    def get(self, item_id: uuid.UUID) -> CustomerRecord | None:
        """A live profile; an erased (anonymised) one reads as missing."""

    @abstractmethod
    def get_by_phone(self, phone: str) -> CustomerRecord | None:
        ...

    @abstractmethod
    def update(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID, changes: dict[str, Any]
    ) -> CustomerRecord | None:
        """Edit a client of the organization; ``None`` when it is not in its base."""

    @abstractmethod
    def update_own_profile(
        self, customer_id: uuid.UUID, changes: dict[str, Any]
    ) -> CustomerRecord | None:
        """The person edits their own name; ``None`` for a missing / erased profile."""

    @abstractmethod
    def link_to_organization(
        self,
        organization_id: uuid.UUID,
        customer_id: uuid.UUID,
        contact_visible: bool = True,
    ) -> bool:
        """Add the customer to the organization's client base. False if already linked."""

    @abstractmethod
    def is_linked(self, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
        ...

    @abstractmethod
    def get_for_organization(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID
    ) -> CustomerRecord | None:
        """A live profile of the organization's base, e-mail hidden when not visible."""

    @abstractmethod
    def list_for_organization(
        self,
        organization_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        phone: str | None = None,
        q: str | None = None,
    ) -> tuple[list[CustomerRecord], str | None]:
        ...

    @abstractmethod
    def remove_from_organization(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID, now: datetime
    ) -> bool:
        """Drop a client from the organization's base; ``False`` if they were not in it."""
