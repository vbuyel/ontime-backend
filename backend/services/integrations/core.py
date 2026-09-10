from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel

from backend.services.shared import DomainEvent


class CalendarEvent(BaseModel):
    booking_id: str
    action: str
    synced_at: datetime


class IntegrationService:
    """In-memory adapter standing in for external calendar providers."""

    def __init__(self) -> None:
        self.calendar_events: list[CalendarEvent] = []

    def handle(self, event: DomainEvent) -> None:
        self.calendar_events.append(
            CalendarEvent(
                booking_id=event.data["booking_id"],
                action=event.name,
                synced_at=event.occurred_at,
            )
        )


def build_router(service: IntegrationService) -> APIRouter:
    router = APIRouter(prefix="/integrations", tags=["integrations"])

    @router.get("/calendar-events", response_model=list[CalendarEvent])
    def list_calendar_events() -> list[CalendarEvent]:
        return service.calendar_events

    return router
