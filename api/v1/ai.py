"""AI Result API: upload a photo, queue a generation, poll the result (no live stream)."""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from api.dependencies import get_ai_service, get_ai_subscription_service
from api.guards import CUSTOMER, require_role
from services.ai.base import AbstractAiService, AbstractAiSubscriptionService
from services.ai.models import Generation, GenerationCreate
from services.auth.models import CurrentUser
from services.exceptions import PermissionDeniedError
from services.portfolio.models import UploadRequest

router = APIRouter(prefix="/ai", tags=["ai"])


def _customer_id(user: CurrentUser) -> str:
    if user.customer_id is None:
        raise PermissionDeniedError("Insufficient permissions")
    return user.customer_id


class UrlResponse(BaseModel):
    url: str


class AiSubscriptionResponse(BaseModel):
    """Optional. ``price_amount`` is what checkout charges when the client subscribes."""

    active: bool
    price_amount: Decimal
    currency: str
    monthly_quota: int
    used_this_month: int
    daily_quota: int
    used_today: int
    capacity_available: bool


@router.post("/subscription/checkout", response_model=UrlResponse)
def subscription_checkout(
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    subscriptions: AbstractAiSubscriptionService = Depends(get_ai_subscription_service),
) -> UrlResponse:
    """Stripe Checkout URL for the AI subscription (activated by the webhook)."""
    return UrlResponse(url=subscriptions.subscription_checkout(_customer_id(user)))


@router.get("/subscription", response_model=AiSubscriptionResponse)
def subscription_status(
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    ai: AbstractAiService = Depends(get_ai_service),
) -> dict:
    return ai.status(_customer_id(user))


@router.post("/upload-url")
def upload_url(
    data: UploadRequest | None = None,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    ai: AbstractAiService = Depends(get_ai_service),
) -> dict:
    """Presigned upload of the client's photo (needs explicit consent when generating)."""
    return ai.upload_url(_customer_id(user), (data or UploadRequest()).content_type)


@router.post("/generations", response_model=Generation, status_code=202)
def create_generation(
    data: GenerationCreate,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    ai: AbstractAiService = Depends(get_ai_service),
) -> Generation:
    """Queue a generation (202); poll ``GET /ai/generations/{id}``."""
    return ai.create(_customer_id(user), data)


@router.get("/generations/{generation_id}", response_model=Generation)
def get_generation(
    generation_id: str,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    ai: AbstractAiService = Depends(get_ai_service),
) -> Generation:
    return ai.get(_customer_id(user), generation_id)
