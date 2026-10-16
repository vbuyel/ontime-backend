"""Audit storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod

from services.audit.records import AuditRecord
from services.pagination import DEFAULT_LIMIT
from services.shared.base_repository import BaseRepository


class AbstractAuditRepository(BaseRepository):
    """Audit storage. Implemented by ``database.repositories.audit.SqlAuditRepository``."""

    @abstractmethod
    def add(self, entry: AuditRecord) -> AuditRecord:
        """``entry.id`` is the outbox event id for relayed events: a redelivery hits the
        primary key and is a no-op (idempotent handler)."""

    @abstractmethod
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[AuditRecord], str | None]:
        ...
