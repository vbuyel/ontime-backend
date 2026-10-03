"""Master portfolio: presigned uploads, validated confirmation, ordering."""
from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field

from services.exceptions import ConflictError, NotFoundError
from services.personnel.service import PersonnelService
from services.shared.events import DomainEvent
from services.storage.service import (
    StorageService,
    new_upload,
    validate_uploaded_image,
)


class PortfolioConfirm(BaseModel):
    storage_key: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=500)


class PortfolioPatch(BaseModel):
    description: str | None = Field(default=None, max_length=500)
    position: int | None = Field(default=None, ge=0)


class UploadRequest(BaseModel):
    content_type: str = "image/jpeg"


class PortfolioItem(BaseModel):
    id: str
    position: int
    description: str
    url: str


class PortfolioService:
    def __init__(self, personnel: PersonnelService, store: Any, storage: StorageService) -> None:
        self._personnel = personnel
        self._store = store
        self._storage = storage

    @staticmethod
    def _prefix(personnel_id: str) -> str:
        return f"portfolio/{personnel_id}/"

    def upload_url(self, personnel_id: str, content_type: str) -> dict[str, Any]:
        self._personnel.get(personnel_id)
        return new_upload(self._prefix(personnel_id), content_type, self._storage)

    def confirm(self, personnel_id: str, data: PortfolioConfirm) -> PortfolioItem:
        self._personnel.get(personnel_id)
        validate_uploaded_image(self._storage, data.storage_key, self._prefix(personnel_id))
        row = self._store.add_item(uuid.UUID(personnel_id), data.storage_key, data.description)
        if row is None:
            self._storage.delete(data.storage_key)
            raise ConflictError("Portfolio is full")
        return self._to_item(row)

    def list_items(self, personnel_id: str) -> list[PortfolioItem]:
        self._personnel.get(personnel_id)
        return [self._to_item(r) for r in self._store.list_items(uuid.UUID(personnel_id))]

    def update(self, personnel_id: str, item_id: str, data: PortfolioPatch) -> PortfolioItem:
        self._personnel.get(personnel_id)
        row = self._store.update_item(
            uuid.UUID(personnel_id),
            self._item_uuid(item_id),
            data.model_dump(exclude_unset=True),
        )
        if row is None:
            raise NotFoundError("Portfolio item not found")
        return self._to_item(row)

    def delete(self, personnel_id: str, item_id: str) -> None:
        master = self._personnel.get(personnel_id)
        if not self._store.delete_item(
            uuid.UUID(personnel_id), self._item_uuid(item_id), uuid.UUID(master.organization_id)
        ):
            raise NotFoundError("Portfolio item not found")

    def handle(self, event: DomainEvent) -> None:
        """Outbox consumer: remove the S3 object of a deleted item (idempotent)."""
        if event.name == "storage.object_deleted":
            self._storage.delete(event.data["storage_key"])

    def _to_item(self, row: dict) -> PortfolioItem:
        return PortfolioItem(
            id=str(row["id"]),
            position=row["position"],
            description=row["description"],
            url=self._storage.url(row["storage_key"]),
        )

    @staticmethod
    def _item_uuid(value: str) -> uuid.UUID:
        try:
            return uuid.UUID(value)
        except ValueError:
            raise NotFoundError("Portfolio item not found") from None
