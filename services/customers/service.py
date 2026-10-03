"""Customer domain service."""
from __future__ import annotations

import uuid

from services.exceptions import NotFoundError
from services.pagination import DEFAULT_LIMIT, Page

from .models import Customer, CustomerCreate
from .protocols import CustomerStore


class CustomerService:
    def __init__(self, store: CustomerStore) -> None:
        self._store = store

    def create(self, data: CustomerCreate) -> Customer:
        raw = self._store.add(
            customer_id=uuid.uuid4(),
            first_name=data.first_name,
            last_name=data.last_name,
            phone=data.phone,
            email=data.email,
        )
        return self._to_domain(raw)

    def get(self, item_id: str) -> Customer:
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise NotFoundError("Customer not found") from None
        raw = self._store.get(pk)
        if raw is None:
            raise NotFoundError("Customer not found") from None
        return self._to_domain(raw)

    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Customer]:
        items, next_cursor = self._store.list_all(cursor=cursor, limit=limit)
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
