"""Staff invitations: an admin invites a master by e-mail."""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from core.config import settings
from services.exceptions import ConflictError, NotFoundError, ValidationError
from services.logging import get_logger
from services.personnel.base import AbstractPersonnelService

from .base import AbstractInvitationService
from .common import as_aware, hash_token, to_response
from .invitation_repository import AbstractInvitationRepository
from .models import AcceptInvitation, InvitationCreate, InvitationResponse, UserResponse
from .records import InvitationRecord, NewInvitation
from .repository import AbstractUserRepository
from .security import hash_password

log = get_logger(__name__)


class InvitationService(AbstractInvitationService):
    def __init__(
        self,
        invitations: AbstractInvitationRepository,
        users: AbstractUserRepository,
        personnel: AbstractPersonnelService,
    ) -> None:
        self._invitations = invitations
        self._users = users
        self._personnel = personnel

    def create_invitation(
        self, organization_id: str, data: InvitationCreate
    ) -> tuple[InvitationResponse, str]:
        personnel = self._personnel.get(data.personnel_id)
        if personnel.organization_id != organization_id:
            raise NotFoundError("Personnel not found")
        self._ensure_free(data.email)
        raw_token = secrets.token_urlsafe(32)
        raw = self._invitations.add_invitation(
            NewInvitation(
                id=uuid.uuid4(),
                organization_id=uuid.UUID(organization_id),
                email=data.email,
                personnel_id=uuid.UUID(personnel.id),
                token_hash=hash_token(raw_token),
                expires_at=datetime.now(UTC) + timedelta(hours=settings.invitation_expire_hours),
            )
        )
        return InvitationResponse(**raw.to_api_dict()), raw_token

    def accept_invitation(self, data: AcceptInvitation) -> UserResponse:
        invitation = self._invitations.get_invitation(hash_token(data.token))
        if invitation is None or not _open(invitation):
            raise ValidationError("Invalid or expired invitation")
        self._ensure_free(invitation.email)
        raw = self._invitations.accept_invitation(
            invitation_id=invitation.id,
            user_id=uuid.uuid4(),
            hashed_password=hash_password(data.password),
        )
        log.info("invitation.accepted", user_id=str(raw.id))
        return to_response(raw)

    def _ensure_free(self, email: str) -> None:
        if self._users.get_by_email(email):
            raise ConflictError("Email already registered")


def _open(invitation: InvitationRecord) -> bool:
    return invitation.accepted_at is None and as_aware(invitation.expires_at) >= datetime.now(UTC)
