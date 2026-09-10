from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, Field

from backend.services.shared import require


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1)
    timezone: str = "UTC"


class Organization(OrganizationCreate):
    id: str


class OrganizationService:
    def __init__(self) -> None:
        self.items: dict[str, Organization] = {}

    def create(self, data: OrganizationCreate) -> Organization:
        item = Organization(id=str(uuid4()), **data.model_dump())
        self.items[item.id] = item
        return item

    def get(self, item_id: str) -> Organization:
        return require(self.items, item_id, "Organization")


def build_router(service: OrganizationService) -> APIRouter:
    router = APIRouter(prefix="/organizations", tags=["organizations"])

    @router.post("", response_model=Organization, status_code=201)
    def create(data: OrganizationCreate) -> Organization:
        return service.create(data)

    @router.get("", response_model=list[Organization])
    def list_all() -> list[Organization]:
        return list(service.items.values())

    return router
