from datetime import time
from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, Field

from backend.services.organizations import OrganizationService
from backend.services.shared import require


class ResourceCreate(BaseModel):
    organization_id: str
    name: str = Field(min_length=1)
    service_ids: set[str]
    work_start: time = time(9)
    work_end: time = time(17)


class Resource(ResourceCreate):
    id: str


class PersonnelService:
    def __init__(self, organizations: OrganizationService) -> None:
        self.organizations = organizations
        self.items: dict[str, Resource] = {}

    def create(self, data: ResourceCreate) -> Resource:
        self.organizations.get(data.organization_id)
        item = Resource(id=str(uuid4()), **data.model_dump())
        self.items[item.id] = item
        return item

    def get(self, item_id: str) -> Resource:
        return require(self.items, item_id, "Resource")

    def eligible(self, service_id: str) -> list[Resource]:
        return [item for item in self.items.values() if service_id in item.service_ids]


def build_router(service: PersonnelService) -> APIRouter:
    router = APIRouter(prefix="/personnel", tags=["personnel"])

    @router.post("", response_model=Resource, status_code=201)
    def create(data: ResourceCreate) -> Resource:
        return service.create(data)

    @router.get("", response_model=list[Resource])
    def list_all() -> list[Resource]:
        return list(service.items.values())

    return router
