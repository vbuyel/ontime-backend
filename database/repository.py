"""
Backward compatibility re-export module.

The repositories have been refactored into domain-aligned modules under
`database.repositories.*` adhering to OOP and SOLID principles.
"""
from database.repositories import (
    BaseSqlRepository,
    SessionMaker,
    SqlAuditRepository,
    SqlBookingRepository,
    SqlCalendarSyncRepository,
    SqlCustomerRepository,
    SqlNotificationRepository,
    SqlOrganizationRepository,
    SqlPersonnelRepository,
    SqlServiceRepository,
)

__all__ = [
    "BaseSqlRepository",
    "SessionMaker",
    "SqlOrganizationRepository",
    "SqlServiceRepository",
    "SqlCustomerRepository",
    "SqlPersonnelRepository",
    "SqlBookingRepository",
    "SqlNotificationRepository",
    "SqlCalendarSyncRepository",
    "SqlAuditRepository",
]
