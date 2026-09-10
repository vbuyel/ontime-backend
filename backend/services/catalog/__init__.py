from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, Field

from backend.services.organizations import OrganizationService
from backend.services.shared import require


class ServiceCreate(BaseModel):
    organization_id: str
    name: str = Field(min_length=1)
    duration_minutes: int = Field(default=60, gt=0)
    buffer_minutes: int = Field(default=0, ge=0)


class OfferedService(ServiceCreate):
    id: str


class CatalogService:
    def __init__(self, organizations: OrganizationService) -> None:
        self.organizations = organizations
        self.items: dict[str, OfferedService] = {}

    def create(self, data: ServiceCreate) -> OfferedService:
        self.organizations.get(data.organization_id)
        item = OfferedService(id=str(uuid4()), **data.model_dump())
        self.items[item.id] = item
        return item

    def get(self, item_id: str) -> OfferedService:
        return require(self.items, item_id, "Service")


def build_router(service: CatalogService) -> APIRouter:
    router = APIRouter(prefix="/services", tags=["services"])

    @router.post("", response_model=OfferedService, status_code=201)
    def create(data: ServiceCreate) -> OfferedService:
        return service.create(data)

    @router.get("", response_model=list[OfferedService])
    def list_all() -> list[OfferedService]:
        return list(service.items.values())

    return router
