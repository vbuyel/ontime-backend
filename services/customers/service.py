"""Customer domain service.

Customers are split in two levels:

* ``customer_profiles`` — a global person (one phone = one profile);
* ``organization_customers`` — the client base of one business.

Business-facing reads always go through the organization link, so one tenant
can never see another tenant's clients.
"""
from __future__ import annotations

import uuid

from services.exceptions import ConflictError, NotFoundError
from services.pagination import DEFAULT_LIMIT, Page

from .models import Customer, CustomerCreate
from .protocols import CustomerStore


def _parse_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


class CustomerService:
    def __init__(self, store: CustomerStore) -> None:
        self._store = store

    def create(self, data: CustomerCreate, organization_id: str) -> Customer:
        """Add a client to *organization_id*'s client base.

        If a global profile with this (E.164) phone already exists it is reused
        and linked instead of failing, so two businesses can serve the same person.
        """
        org_id = uuid.UUID(organization_id)
        existing = self._store.get_by_phone(data.phone)
        if existing is None:
            raw = self._store.add(
                customer_id=uuid.uuid4(),
                first_name=data.first_name,
                last_name=data.last_name,
                phone=data.phone,
                email=data.email,
            )
        else:
            raw = existing
        if not self._store.link_to_organization(org_id, raw["id"]):
            raise ConflictError("A customer with this phone already exists")
        return self._to_domain(raw)

    def get(self, item_id: str) -> Customer:
        """Global lookup — internal use only (notifications, booking validation)."""
        pk = _parse_uuid(item_id)
        raw = self._store.get(pk) if pk else None
        if raw is None:
            raise NotFoundError("Customer not found")
        return self._to_domain(raw)

    def get_for_organization(self, organization_id: str, item_id: str) -> Customer:
        """Tenant-scoped lookup: 404 unless the customer is in the organization's base."""
        pk = _parse_uuid(item_id)
        if pk is None or not self._store.is_linked(uuid.UUID(organization_id), pk):
            raise NotFoundError("Customer not found")
        return self.get(item_id)

    def ensure_linked(self, organization_id: str, customer_id: str) -> None:
        """Idempotently add an existing customer to an organization's client base."""
        self._store.link_to_organization(uuid.UUID(organization_id), uuid.UUID(customer_id))

    def list_for_organization(
        self,
        organization_id: str,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Customer]:
        items, next_cursor = self._store.list_for_organization(
            uuid.UUID(organization_id), cursor=cursor, limit=limit
        )
        return Page(
            items=[self._to_domain(r) for r in items],
            next_cursor=next_cursor,
            limit=limit,
        )

    @staticmethod
    def _to_domain(raw: dict) -> Customer:
        return Customer(
            id=str(raw["id"]),
            first_name=raw["first_name"],
            last_name=raw["last_name"],
            phone=raw["phone"],
            email=raw.get("email"),
        )
