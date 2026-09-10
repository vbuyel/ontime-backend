from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, Field

from backend.services.organizations import OrganizationService
from backend.services.shared import require


class CustomerCreate(BaseModel):
    organization_id: str
    name: str = Field(min_length=1)
    email: str = Field(min_length=3)


class Customer(CustomerCreate):
    id: str


class CustomerService:
    def __init__(self, organizations: OrganizationService) -> None:
        self.organizations = organizations
        self.items: dict[str, Customer] = {}

    def create(self, data: CustomerCreate) -> Customer:
        self.organizations.get(data.organization_id)
        item = Customer(id=str(uuid4()), **data.model_dump())
        self.items[item.id] = item
        return item

    def get(self, item_id: str) -> Customer:
        return require(self.items, item_id, "Customer")


def build_router(service: CustomerService) -> APIRouter:
    router = APIRouter(prefix="/customers", tags=["customers"])

    @router.post("", response_model=Customer, status_code=201)
    def create(data: CustomerCreate) -> Customer:
        return service.create(data)

    @router.get("", response_model=list[Customer])
    def list_all() -> list[Customer]:
        return list(service.items.values())

    return router
