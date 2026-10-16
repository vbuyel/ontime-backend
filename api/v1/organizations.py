"""Organization API v1 endpoints.

Organizations are created only through ``POST /auth/register/business`` (together
with their first admin), so there is no public create endpoint.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from api.dependencies import (
    get_invitation_service,
    get_message_queue,
    get_organization_service,
)
from api.guards import ADMIN, STAFF, ensure_same_organization, require_role, tenant_id
from core.config import settings
from services.auth.base import AbstractInvitationService
from services.auth.models import CurrentUser, InvitationCreate, InvitationResponse
from services.notifications.base import AbstractMessageQueue
from services.organizations.base import AbstractOrganizationService
from services.organizations.models import (
    Organization,
    OrganizationSettingsUpdate,
    OrganizationUpdate,
)
from services.pagination import Page

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.get("", response_model=Page[Organization])
def list_organizations(
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: AbstractOrganizationService = Depends(get_organization_service),
) -> Page[Organization]:
    """The caller's own organization (a tenant never sees other tenants)."""
    return Page(items=[service.get(tenant_id(user))], next_cursor=None, limit=1)


@router.patch("/me", response_model=Organization)
def update_my_organization(
    data: OrganizationUpdate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractOrganizationService = Depends(get_organization_service),
) -> Organization:
    """Partially update the caller's organization: name, timezone, slot step, minimum lead time,
    address.

    Only the fields that are sent change. ``address: null`` clears the address. Existing
    bookings are stored in UTC and are not moved when the timezone changes.
    """
    return service.update(tenant_id(user), data.changes())


@router.get("/{organization_id}", response_model=Organization)
def get_organization(
    organization_id: uuid.UUID,
    service: AbstractOrganizationService = Depends(get_organization_service),
) -> Organization:
    """Public storefront data (name, timezone, address, slot settings) of an organization."""
    return service.get(str(organization_id))


@router.patch("/{organization_id}/settings", response_model=Organization)
def update_organization_settings(
    organization_id: str,
    data: OrganizationSettingsUpdate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractOrganizationService = Depends(get_organization_service),
) -> Organization:
    """Change booking settings: slot step and minimum lead time."""
    ensure_same_organization(user, organization_id)
    return service.update_settings(organization_id, data)


@router.post(
    "/{organization_id}/invitations",
    response_model=InvitationResponse,
    status_code=201,
)
def invite_staff(
    organization_id: str,
    data: InvitationCreate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    invitations: AbstractInvitationService = Depends(get_invitation_service),
    queue: AbstractMessageQueue = Depends(get_message_queue),
) -> InvitationResponse:
    """Invite a master by e-mail; the link lets them set a password and join."""
    ensure_same_organization(user, organization_id)
    invitation, raw_token = invitations.create_invitation(organization_id, data)
    queue.invitation(
        invitation.email,
        f"{settings.frontend_url}/accept-invitation?token={raw_token}",
        settings.invitation_expire_hours,
        organization_id=uuid.UUID(organization_id),
    )
    return invitation


@router.delete("/{organization_id}", status_code=204)
def delete_organization(
    organization_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractOrganizationService = Depends(get_organization_service),
) -> None:
    """Archive the organization (soft delete + anonymisation, never a cascade).

    Live bookings are cancelled (clients are notified), services and masters are retired,
    all accounts of the business are disabled and client data that belongs to nobody else
    is erased. Payments and the bookings they refer to are kept as the financial archive
    (open question A.7). Irreversible.
    """
    ensure_same_organization(user, organization_id)
    service.delete(organization_id)
