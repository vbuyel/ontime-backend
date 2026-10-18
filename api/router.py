"""Unified API aggregate router."""
from __future__ import annotations

from fastapi import APIRouter

from .v1.ai import router as ai_router
from .v1.analytics import router as analytics_router
from .v1.audit import router as audit_router
from .v1.auth import router as auth_router
from .v1.availability import router as availability_router
from .v1.billing import router as billing_router
from .v1.bookings import router as booking_router
from .v1.catalog import router as catalog_router
from .v1.customers import router as customer_router
from .v1.health import router as health_router
from .v1.integrations import router as integration_router
from .v1.notifications import router as notification_router
from .v1.organizations import router as organization_router
from .v1.personnel import router as personnel_router
from .v1.reviews import router as review_router
from .v1.watches import router as watch_router
from .v1.webhooks import router as webhook_router

# Unified v1 router
api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(organization_router)
api_v1_router.include_router(catalog_router)
api_v1_router.include_router(customer_router)
api_v1_router.include_router(personnel_router)
api_v1_router.include_router(availability_router)
api_v1_router.include_router(booking_router)
api_v1_router.include_router(review_router)
api_v1_router.include_router(notification_router)
api_v1_router.include_router(integration_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(analytics_router)
api_v1_router.include_router(billing_router)
api_v1_router.include_router(watch_router)
api_v1_router.include_router(webhook_router)
api_v1_router.include_router(ai_router)

# Root API router
api_router = APIRouter()
api_router.include_router(api_v1_router, prefix="/v1")
