"""Unified API v1 aggregate router."""
from __future__ import annotations

from fastapi import APIRouter

from .audit import router as audit_router
from .availability import router as availability_router
from .bookings import router as booking_router
from .catalog import router as catalog_router
from .customers import router as customer_router
from .health import router as health_router
from .integrations import router as integration_router
from .notifications import router as notification_router
from .organizations import router as organization_router
from .personnel import router as personnel_router

api_v1_router = APIRouter()

# Include all domain routers into the unified v1 router
api_v1_router.include_router(health_router)
api_v1_router.include_router(organization_router)
api_v1_router.include_router(catalog_router)
api_v1_router.include_router(customer_router)
api_v1_router.include_router(personnel_router)
api_v1_router.include_router(availability_router)
api_v1_router.include_router(booking_router)
api_v1_router.include_router(notification_router)
api_v1_router.include_router(integration_router)
api_v1_router.include_router(audit_router)
