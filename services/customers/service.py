"""Customer domain service.

Customers are split in two levels:

* ``customer_profiles`` — a global person (one phone = one profile);
* ``organization_customers`` — the client base of one business.

Business-facing reads always go through the organization link, so one tenant
can never see another tenant's clients.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from services.customers.base import AbstractCustomerService
from services.exceptions import ConflictError, NotFoundError, ValidationError
from services.pagination import DEFAULT_LIMIT, Page

from .models import Customer, CustomerCreate
from .phone import normalize_phone
from .records import CustomerRecord
from .repository import AbstractCustomerRepository


def _parse_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _name_key(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


def _same_person(profile: CustomerRecord, data: CustomerCreate) -> bool:
    """The caller already knows who the existing profile belongs to."""
    return _name_key(profile.first_name) == _name_key(data.first_name) and _name_key(
        profile.last_name
    ) == _name_key(data.last_name)


class CustomerService(AbstractCustomerService):
    def __init__(self, store: AbstractCustomerRepository) -> None:
        self._store = store

    def create(self, data: CustomerCreate, organization_id: str) -> Customer:
        """Add a client to *organization_id*'s client base.

        If a global profile with this (E.164) phone already exists it is reused
        and linked instead of failing, so two businesses can serve the same person —
        but only when the submitted name matches it, and the business then does not
        see the stored e-mail (nor can it search by it). Otherwise any business could
        type in a name and a phone number and read back a stranger's e-mail. The e-mail
        becomes visible once the person books with that business.
        """
        org_id = uuid.UUID(organization_id)
        existing = self._store.get_by_phone(data.phone)
        if existing is not None and not _same_person(existing, data):
            raise ConflictError("A customer with this phone already exists")
        if existing is None:
            raw = self._store.add(
                customer_id=uuid.uuid4(),
                first_name=data.first_name,
                last_name=data.last_name,
                phone=data.phone,
                email=data.email,
            )
        else:
            # Linked by phone + name only: the business does not get the stored e-mail.
            raw = existing.replace(email=None)
        if not self._store.link_to_organization(
            org_id, raw.id, contact_visible=existing is None
        ):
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
        raw = (
            self._store.get_for_organization(uuid.UUID(organization_id), pk)
            if pk is not None
            else None
        )
        if raw is None:
            raise NotFoundError("Customer not found")
        return self._to_domain(raw)

    def update(self, organization_id: str, item_id: str, changes: dict[str, Any]) -> Customer:
        """Edit a client of the organization (see the repository for the sharing rule)."""
        pk = _parse_uuid(item_id)
        raw = (
            self._store.update(uuid.UUID(organization_id), pk, changes) if pk is not None else None
        )
        if raw is None:
            raise NotFoundError("Customer not found")
        return self._to_domain(raw)

    def update_own_profile(self, customer_id: str, changes: dict[str, Any]) -> Customer:
        """A customer changes their own name (businesses cannot touch a shared profile)."""
        pk = _parse_uuid(customer_id)
        raw = self._store.update_own_profile(pk, changes) if pk is not None else None
        if raw is None:
            raise NotFoundError("Customer not found")
        return self._to_domain(raw)

    def delete(self, organization_id: str, item_id: str) -> None:
        """Remove a client from the organization's base (erasing the profile if orphaned)."""
        pk = _parse_uuid(item_id)
        if pk is None or not self._store.remove_from_organization(
            uuid.UUID(organization_id), pk, datetime.now(UTC)
        ):
            raise NotFoundError("Customer not found")

    def ensure_linked(self, organization_id: str, customer_id: str) -> None:
        """Idempotently add an existing customer to an organization's client base."""
        self._store.link_to_organization(uuid.UUID(organization_id), uuid.UUID(customer_id))

    def list_for_organization(
        self,
        organization_id: str,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        phone: str | None = None,
        q: str | None = None,
    ) -> Page[Customer]:
        """Clients of the organization; ``phone`` is an exact match after E.164 normalisation."""
        items, next_cursor = self._store.list_for_organization(
            uuid.UUID(organization_id),
            cursor=cursor,
            limit=limit,
            phone=_normalized_phone(phone),
            q=(q or "").strip() or None,
        )
        return Page(items=[self._to_domain(r) for r in items], next_cursor=next_cursor, limit=limit)

    @staticmethod
    def _to_domain(raw: CustomerRecord) -> Customer:
        return Customer(
            id=str(raw.id),
            first_name=raw.first_name,
            last_name=raw.last_name,
            phone=raw.phone,
            email=raw.email,
        )


def _normalized_phone(phone: str | None) -> str | None:
    """E.164 form of a search phone; an unparsable one is a 422."""
    if phone is None:
        return None
    try:
        return normalize_phone(phone)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
