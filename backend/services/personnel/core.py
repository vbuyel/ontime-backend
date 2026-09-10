from datetime import time
from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, Field

from backend.services.organizations import OrganizationService
from backend.services.shared import require


class PersonnelCreate(BaseModel):
    organization_id: str
    name: str = Field(min_length=1)
    service_ids: set[str]
    work_start: time = time(9)
    work_end: time = time(17)


class Personnel(PersonnelCreate):
    id: str


class PersonnelService:
    def __init__(self, organizations: OrganizationService) -> None:
        self.organizations = organizations
        self.items: dict[str, Personnel] = {}

    def create(self, data: PersonnelCreate) -> Personnel:
        self.organizations.get(data.organization_id)
        item = Personnel(**data.model_dump(), id=str(uuid4()))
        self.items[item.id] = item
        return item

    def get(self, item_id: str) -> Personnel:
        return require(self.items, item_id, "Personnel")

    def eligible(self, service_id: str) -> list[Personnel]:
        return [item for item in self.items.values() if service_id in item.service_ids]


def build_router(service: PersonnelService) -> APIRouter:
    router = APIRouter(prefix="/personnel", tags=["personnel"])

    @router.post("", response_model=Personnel, status_code=201)
    def create(data: PersonnelCreate) -> Personnel:
        return service.create(data)

    @router.get("", response_model=list[Personnel])
    def list_all() -> list[Personnel]:
        return service.items.values()

    return router
