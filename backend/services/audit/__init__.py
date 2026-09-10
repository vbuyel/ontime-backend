from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from backend.services.shared import DomainEvent


class AuditEntry(BaseModel):
    event: str
    data: dict[str, Any]
    occurred_at: datetime


class AuditService:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def handle(self, event: DomainEvent) -> None:
        self.entries.append(
            AuditEntry(
                event=event.name,
                data=event.data,
                occurred_at=event.occurred_at,
            )
        )


def build_router(service: AuditService) -> APIRouter:
    router = APIRouter(prefix="/audit", tags=["audit"])

    @router.get("", response_model=list[AuditEntry])
    def list_all() -> list[AuditEntry]:
        return service.entries

    return router
