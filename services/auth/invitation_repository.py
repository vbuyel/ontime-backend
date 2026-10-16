"""Staff invitation storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod

from services.auth.records import InvitationRecord, NewInvitation, UserRecord
from services.shared.base_repository import BaseRepository


class AbstractInvitationRepository(BaseRepository):
    """Staff invitation storage.

    Implemented by ``database.repositories.invitation.SqlInvitationRepository``.
    """

    @abstractmethod
    def add_invitation(self, new: NewInvitation) -> InvitationRecord:
        ...

    @abstractmethod
    def get_invitation(self, token_hash: str) -> InvitationRecord | None:
        ...

    @abstractmethod
    def accept_invitation(
        self, invitation_id: uuid.UUID, user_id: uuid.UUID, hashed_password: str
    ) -> UserRecord:
        """Atomically mark the invitation accepted and create the staff user."""
