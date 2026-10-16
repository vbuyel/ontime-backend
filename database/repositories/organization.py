"""Organization repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from database.models.booking import BookingRow
from database.models.catalog import ServiceRow
from database.models.customer import OrganizationCustomerRow
from database.models.organization import OrganizationRow
from database.models.personnel import PersonnelRow, PersonnelServiceRow
from database.models.user import InvitationRow, UserRow
from services.organizations.records import OrganizationRecord
from services.organizations.repository import AbstractOrganizationRepository
from services.pagination import DEFAULT_LIMIT

from .base import BaseSqlRepository, to_record
from .erasure import (
    anonymize_customers,
    cancel_active_bookings,
    deactivate_users,
    orphaned_customers,
)
from .outbox import outbox_event
from .paging import Keyset

_KEYSET = Keyset(OrganizationRow.created_at, OrganizationRow.id)
_SETTINGS = ("name", "timezone", "slot_step_minutes", "min_lead_minutes", "address")


class SqlOrganizationRepository(BaseSqlRepository, AbstractOrganizationRepository):
    def add(self, organization_id: uuid.UUID, name: str, timezone_: str) -> OrganizationRecord:
        row = OrganizationRow(id=organization_id, name=name, timezone=timezone_)
        with self._transaction() as s:
            s.add(row)
            s.flush()
            s.refresh(row)
            return to_record(OrganizationRecord, row)

    def update(self, item_id: uuid.UUID, changes: dict[str, Any]) -> OrganizationRecord | None:
        """Partial update of name / timezone / booking settings; ``None`` if missing."""
        with self._transaction() as s:
            row = s.get(OrganizationRow, item_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            for field in _SETTINGS:
                if field in changes:
                    setattr(row, field, changes[field])
            s.flush()
            s.refresh(row)
            return to_record(OrganizationRecord, row)

    def soft_delete(self, item_id: uuid.UUID, now: datetime) -> bool:
        """Archive an organization (open question A.7): no physical DELETE, ever.

        In one transaction: live bookings are cancelled (the clients are told through
        the normal ``booking.cancelled`` events), services and masters are retired,
        every account of the business is disabled, and the personal data of clients
        that belonged to nobody else is erased. ``payment_transactions`` and the
        bookings they refer to stay as the financial archive. Integrations (Stripe
        subscription, Google tokens, S3 files) are cleaned up by handlers of the
        ``organization.deleted`` outbox event, not by the database.
        """
        with self._transaction() as s:
            row = s.get(OrganizationRow, item_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return False
            cancel_active_bookings(
                s,
                BookingRow.organization_id == item_id,
                now=now,
                cancelled_by="business",
                reason="organization_deleted",
            )
            _retire_offer(s, item_id, now)
            deactivate_users(s, UserRow.organization_id == item_id)
            _release_clients(s, item_id, now)
            row.deleted_at = now
            s.add(_deleted_event(item_id))
            return True

    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> OrganizationRecord | None:
        with self._session() as s:
            row = s.get(OrganizationRow, item_id)
            if row is None or (row.deleted_at is not None and not include_deleted):
                return None
            return to_record(OrganizationRecord, row)

    def list_all(
        self, cursor: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> tuple[list[OrganizationRecord], str | None]:
        stmt = select(OrganizationRow).where(OrganizationRow.deleted_at.is_(None))
        with self._session() as s:
            rows, next_cursor = _KEYSET.page(s, stmt, cursor, limit)
            return [to_record(OrganizationRecord, r) for r in rows], next_cursor


def _retire_offer(s: Session, organization_id: uuid.UUID, now: datetime) -> None:
    """Services and masters are retired, assignments and open invitations dropped."""
    s.execute(
        update(ServiceRow)
        .where(ServiceRow.organization_id == organization_id, ServiceRow.deleted_at.is_(None))
        .values(deleted_at=now, active=False)
    )
    s.execute(
        update(PersonnelRow)
        .where(PersonnelRow.organization_id == organization_id, PersonnelRow.deleted_at.is_(None))
        .values(deleted_at=now)
    )
    assignments = PersonnelServiceRow.organization_id == organization_id
    s.execute(delete(PersonnelServiceRow).where(assignments))
    s.execute(delete(InvitationRow).where(InvitationRow.organization_id == organization_id))


def _release_clients(s: Session, organization_id: uuid.UUID, now: datetime) -> None:
    """Unlink the client base; clients that belonged to nobody else are erased."""
    of_org = OrganizationCustomerRow.organization_id == organization_id
    client_ids = list(
        s.execute(select(OrganizationCustomerRow.customer_id).where(of_org)).scalars()
    )
    s.execute(delete(OrganizationCustomerRow).where(of_org))
    anonymize_customers(s, orphaned_customers(s, client_ids), now)


def _deleted_event(organization_id: uuid.UUID) -> Any:
    return outbox_event(
        aggregate_type="organization",
        aggregate_id=organization_id,
        organization_id=organization_id,
        event_type="organization.deleted",
        payload={"organization_id": str(organization_id)},
    )
