"""Organization repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import and_, delete, or_, select, update

from database.models.booking import BookingRow
from database.models.catalog import ServiceRow
from database.models.customer import OrganizationCustomerRow
from database.models.organization import OrganizationRow
from database.models.personnel import PersonnelRow, PersonnelServiceRow
from database.models.user import InvitationRow, UserRow
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository
from .erasure import (
    anonymize_customers,
    cancel_active_bookings,
    deactivate_users,
    orphaned_customers,
)
from .outbox import outbox_event


class SqlOrganizationRepository(BaseSqlRepository):
    """
    PostgreSQL repository for Organization aggregate root.

    ISP: exposes add / get / update / soft_delete / list_all — exactly what
    OrganizationService needs.
    """

    @staticmethod
    def _to_dict(row: OrganizationRow) -> dict:
        return {
            "id": row.id,
            "name": row.name,
            "timezone": row.timezone,
            "slot_step_minutes": row.slot_step_minutes,
            "min_lead_minutes": row.min_lead_minutes,
            "address": row.address,
            "legal_form": row.legal_form,
            "unp": row.unp,
            "legal_address": row.legal_address,
            "registration_date": row.registration_date,
            "created_at": row.created_at,
        }

    # --- write ---

    def add(self, organization_id: uuid.UUID, name: str, timezone_: str) -> dict:
        row = OrganizationRow(id=organization_id, name=name, timezone=timezone_)
        with self._transaction() as s:
            s.add(row)
            s.flush()
            s.refresh(row)
            return self._to_dict(row)

    def update(self, item_id: uuid.UUID, changes: dict[str, Any]) -> dict | None:
        """Partial update of name / timezone / booking settings; ``None`` if missing."""
        with self._transaction() as s:
            row = s.get(OrganizationRow, item_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            for field in ("name", "timezone", "slot_step_minutes", "min_lead_minutes", "address"):
                if field in changes:
                    setattr(row, field, changes[field])
            s.flush()
            s.refresh(row)
            return self._to_dict(row)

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
            s.execute(
                update(ServiceRow)
                .where(ServiceRow.organization_id == item_id, ServiceRow.deleted_at.is_(None))
                .values(deleted_at=now, active=False)
            )
            s.execute(
                update(PersonnelRow)
                .where(PersonnelRow.organization_id == item_id, PersonnelRow.deleted_at.is_(None))
                .values(deleted_at=now)
            )
            s.execute(
                delete(PersonnelServiceRow).where(PersonnelServiceRow.organization_id == item_id)
            )
            s.execute(delete(InvitationRow).where(InvitationRow.organization_id == item_id))
            deactivate_users(s, UserRow.organization_id == item_id)

            client_ids = list(
                s.execute(
                    select(OrganizationCustomerRow.customer_id).where(
                        OrganizationCustomerRow.organization_id == item_id
                    )
                ).scalars()
            )
            s.execute(
                delete(OrganizationCustomerRow).where(
                    OrganizationCustomerRow.organization_id == item_id
                )
            )
            anonymize_customers(s, orphaned_customers(s, client_ids), now)

            row.deleted_at = now
            s.add(
                outbox_event(
                    aggregate_type="organization",
                    aggregate_id=item_id,
                    organization_id=item_id,
                    event_type="organization.deleted",
                    payload={"organization_id": str(item_id)},
                )
            )
            return True

    # --- read ---

    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> dict | None:
        with self._session() as s:
            row = s.get(OrganizationRow, item_id)
            if row is None or (row.deleted_at is not None and not include_deleted):
                return None
            return self._to_dict(row)

    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(OrganizationRow).where(OrganizationRow.deleted_at.is_(None))

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    OrganizationRow.created_at > cursor_ts,
                    and_(
                        OrganizationRow.created_at == cursor_ts,
                        OrganizationRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            OrganizationRow.created_at.asc(), OrganizationRow.id.asc()
        ).limit(limit_val + 1)

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].created_at, items[-1].id)
            else:
                items = rows

            return [self._to_dict(r) for r in items], next_cursor
