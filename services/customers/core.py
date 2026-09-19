"""
Customers service — owns client identity, contact information, and preferences.

Breaking change vs. original: CustomerCreate now requires `phone` (unique per DB schema).
"""
from __future__ import annotations

import uuid
from typing import Protocol

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class CustomerCreate(BaseModel):
    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    phone: str = Field(min_length=7)
    email: str | None = None


class Customer(CustomerCreate):
    id: str


# ---------------------------------------------------------------------------
# Storage protocol
# ---------------------------------------------------------------------------


class CustomerStore(Protocol):
    def add(
        self,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str | None,
    ) -> dict: ...
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def list_all(self) -> list[dict]: ...


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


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
            raise HTTPException(404, "Customer not found")
        raw = self._store.get(pk)
        if raw is None:
            raise HTTPException(404, "Customer not found")
        return self._to_domain(raw)

    def list_all(self) -> list[Customer]:
        return [self._to_domain(r) for r in self._store.list_all()]

    @staticmethod
    def _to_domain(raw: dict) -> Customer:
        return Customer(
            id=str(raw["id"]),
            first_name=raw["first_name"],
            last_name=raw["last_name"],
            phone=raw["phone"],
            email=raw.get("email"),
        )


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: CustomerService) -> APIRouter:
    router = APIRouter(prefix="/customers", tags=["customers"])

    @router.post("", response_model=Customer, status_code=201)
    def create(data: CustomerCreate) -> Customer:
        return service.create(data)

    @router.get("", response_model=list[Customer])
    def list_all() -> list[Customer]:
        return service.list_all()

    return router
