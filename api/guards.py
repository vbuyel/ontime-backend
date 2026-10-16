"""Authorization guards (RBAC) and tenant-scope helpers.

Roles: ``admin`` (organization owner), ``staff`` (a master of the organization),
``customer`` (marketplace client, no organization).

Tenant scope rule: for ``admin``/``staff`` the organization is **always taken from
the authenticated user**, never from a query parameter or request body. Resources
that belong to another organization are reported as 404, not 403, so their
existence is not revealed.
"""
from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends

from api.dependencies import get_current_user
from services.auth.models import CurrentUser
from services.exceptions import NotFoundError, PermissionDeniedError

ADMIN = "admin"
STAFF = "staff"
CUSTOMER = "customer"


def require_role(*roles: str) -> Callable[..., CurrentUser]:
    """FastAPI dependency factory: the user must have one of *roles* (else 403)."""

    def guard(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in roles:
            raise PermissionDeniedError("Insufficient permissions")
        return user

    return guard


def tenant_id(user: CurrentUser) -> str:
    """The organization of an ``admin``/``staff`` user."""
    if user.organization_id is None:
        raise PermissionDeniedError("Insufficient permissions")
    return user.organization_id


def ensure_same_organization(user: CurrentUser, organization_id: str) -> None:
    """404 unless *organization_id* is the user's own organization."""
    if user.organization_id != organization_id:
        raise NotFoundError("Organization not found")
