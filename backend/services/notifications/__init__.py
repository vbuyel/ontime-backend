from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel

from backend.services.shared import DomainEvent


class Notification(BaseModel):
    booking_id: str
    kind: str
    created_at: datetime


class NotificationService:
    def __init__(self) -> None:
        self.items: list[Notification] = []

    def handle(self, event: DomainEvent) -> None:
        self.items.append(
            Notification(
                booking_id=event.data["booking_id"],
                kind=event.name,
                created_at=event.occurred_at,
            )
        )


def build_router(service: NotificationService) -> APIRouter:
    router = APIRouter(prefix="/notifications", tags=["notifications"])

    @router.get("", response_model=list[Notification])
    def list_all() -> list[Notification]:
        return service.items

    return router
