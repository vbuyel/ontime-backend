"""Staff invitations: an admin invites a master; accepting creates the staff account."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from database.models.user import InvitationRow, UserRow
from services.auth.invitation_repository import AbstractInvitationRepository
from services.auth.records import InvitationRecord, NewInvitation, UserRecord
from services.exceptions import ConflictError, NotFoundError

from .base import BaseSqlRepository, to_record
from .user import user_record
from .user_conflicts import account_conflicts


class SqlInvitationRepository(BaseSqlRepository, AbstractInvitationRepository):
    def add_invitation(self, new: NewInvitation) -> InvitationRecord:
        row = InvitationRow(**dataclasses.asdict(new), role="staff")
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return to_record(InvitationRecord, row)

    def get_invitation(self, token_hash: str) -> InvitationRecord | None:
        stmt = select(InvitationRow).where(InvitationRow.token_hash == token_hash)
        with self._session() as s:
            row = s.execute(stmt).scalars().first()
            return to_record(InvitationRecord, row) if row is not None else None

    def accept_invitation(
        self, invitation_id: uuid.UUID, user_id: uuid.UUID, hashed_password: str
    ) -> UserRecord:
        """Atomically mark the invitation accepted and create the staff user."""
        stmt = select(InvitationRow).where(InvitationRow.id == invitation_id).with_for_update()
        with account_conflicts(), self._transaction() as s:
            invitation = s.execute(stmt).scalar_one_or_none()
            if invitation is None:
                raise NotFoundError("Invitation not found")
            if invitation.accepted_at is not None:
                raise ConflictError("Invitation already accepted")
            invitation.accepted_at = datetime.now(UTC)
            row = _staff_user(invitation, user_id, hashed_password)
            s.add(row)
            s.flush()
            return user_record(row)


def _staff_user(invitation: InvitationRow, user_id: uuid.UUID, hashed_password: str) -> UserRow:
    return UserRow(
        id=user_id,
        organization_id=invitation.organization_id,
        personnel_id=invitation.personnel_id,
        email=invitation.email,
        hashed_password=hashed_password,
        role=invitation.role,
    )
