"""Billing storage: subscriptions, invoices, Connect state."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.catalog import ServiceRow
from database.models.features import InvoiceRow, SubscriptionRow
from database.models.organization import OrganizationRow
from database.models.personnel import PersonnelRow
from database.models.user import UserRow
from services.billing.records import (
    BillingOrganizationRecord,
    InvoiceRecord,
    SubscriptionRecord,
)
from services.billing.repository import AbstractBillingRepository

from .base import BaseSqlRepository, to_record

# Columns an invoice upsert leaves alone.
_INVOICE_KEEP = (
    "id",
    "organization_id",
    "stripe_invoice_id",
    "penalty_percentage",
    "penalty_amount",
)


def _sub(row: SubscriptionRow) -> SubscriptionRecord:
    return to_record(SubscriptionRecord, row)


def _invoice(row: InvoiceRow) -> InvoiceRecord:
    return to_record(InvoiceRecord, row)


class SqlBillingRepository(BaseSqlRepository, AbstractBillingRepository):
    # --- subscriptions ------------------------------------------------------
    def get_subscription(self, organization_id: uuid.UUID) -> SubscriptionRecord | None:
        with self._session() as s:
            row = s.execute(
                select(SubscriptionRow).where(SubscriptionRow.organization_id == organization_id)
            ).scalar_one_or_none()
            return _sub(row) if row else None

    def find_subscription(
        self, *, stripe_subscription_id: str | None = None, stripe_customer_id: str | None = None
    ) -> SubscriptionRecord | None:
        stmt = select(SubscriptionRow)
        if stripe_subscription_id:
            stmt = stmt.where(SubscriptionRow.stripe_subscription_id == stripe_subscription_id)
        elif stripe_customer_id:
            stmt = stmt.where(SubscriptionRow.stripe_customer_id == stripe_customer_id)
        else:
            return None
        with self._session() as s:
            row = s.execute(stmt.limit(1)).scalar_one_or_none()
            return _sub(row) if row else None

    def create_subscription(self, **fields: Any) -> SubscriptionRecord:
        """Idempotent per organization (``UNIQUE(organization_id)``)."""
        fields.setdefault("id", uuid.uuid4())
        with self._transaction() as s:
            s.execute(
                pg_insert(SubscriptionRow)
                .values(**fields)
                .on_conflict_do_nothing(index_elements=["organization_id"])
            )
            row = s.execute(
                select(SubscriptionRow).where(
                    SubscriptionRow.organization_id == fields["organization_id"]
                )
            ).scalar_one()
            return _sub(row)

    def update_subscription(
        self, organization_id: uuid.UUID, **fields: Any
    ) -> SubscriptionRecord | None:
        with self._transaction() as s:
            row = s.execute(
                select(SubscriptionRow)
                .where(SubscriptionRow.organization_id == organization_id)
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                return None
            for k, v in fields.items():
                setattr(row, k, v)
            s.flush()
            return _sub(row)

    def replace_plan(
        self,
        organization_id: uuid.UUID,
        *,
        seen_changed_at: datetime | None,
        seen_personnel: int | None,
        personnel: int | None,
        services: int | None,
        changed_at: datetime | None,
    ) -> SubscriptionRecord | None:
        """Write the plan only if it is still the one that was read; ``None`` otherwise."""
        with self._transaction() as s:
            row = s.execute(
                select(SubscriptionRow)
                .where(SubscriptionRow.organization_id == organization_id)
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                return None
            if row.plan_changed_at != seen_changed_at or row.plan_personnel != seen_personnel:
                return None
            row.plan_personnel = personnel
            row.plan_services = services
            row.plan_changed_at = changed_at
            s.flush()
            return _sub(row)

    def list_past_due(self) -> list[SubscriptionRecord]:
        with self._session() as s:
            rows = s.execute(
                select(SubscriptionRow).where(
                    SubscriptionRow.past_due_since.is_not(None),
                    SubscriptionRow.status.in_(("past_due", "unpaid")),
                )
            ).scalars()
            return [_sub(r) for r in rows]

    def count_personnel(self, organization_id: uuid.UUID) -> int:
        with self._session() as s:
            return len(
                s.execute(
                    select(PersonnelRow.id).where(
                        PersonnelRow.organization_id == organization_id,
                        PersonnelRow.deleted_at.is_(None),
                    )
                ).all()
            )

    def count_services(self, organization_id: uuid.UUID) -> int:
        """Live catalogue services; a retired one frees its place in the plan."""
        with self._session() as s:
            return len(
                s.execute(
                    select(ServiceRow.id).where(
                        ServiceRow.organization_id == organization_id,
                        ServiceRow.deleted_at.is_(None),
                    )
                ).all()
            )

    # --- invoices -------------------------------------------------------------
    def upsert_invoice(self, **fields: Any) -> InvoiceRecord:
        """Mirror a Stripe invoice; penalties (set by the overdue job) are never overwritten."""
        fields.setdefault("id", uuid.uuid4())
        mirrored = {k: v for k, v in fields.items() if k not in _INVOICE_KEEP}
        insert = pg_insert(InvoiceRow).values(**fields)
        same_invoice = InvoiceRow.stripe_invoice_id == fields["stripe_invoice_id"]
        stored = select(InvoiceRow).where(same_invoice)
        with self._transaction() as s:
            s.execute(
                insert.on_conflict_do_update(index_elements=["stripe_invoice_id"], set_=mirrored)
            )
            return _invoice(s.execute(stored).scalar_one())

    def update_invoice(self, invoice_id: uuid.UUID, **fields: Any) -> None:
        with self._transaction() as s:
            s.execute(update(InvoiceRow).where(InvoiceRow.id == invoice_id).values(**fields))

    def list_invoices(self, organization_id: uuid.UUID, limit: int = 100) -> list[InvoiceRecord]:
        with self._session() as s:
            rows = s.execute(
                select(InvoiceRow)
                .where(InvoiceRow.organization_id == organization_id)
                .order_by(InvoiceRow.created_at.desc(), InvoiceRow.id)
                .limit(limit)
            ).scalars()
            return [_invoice(r) for r in rows]

    def get_invoice(
        self, organization_id: uuid.UUID, invoice_id: uuid.UUID
    ) -> InvoiceRecord | None:
        with self._session() as s:
            row = s.get(InvoiceRow, invoice_id)
            if row is None or row.organization_id != organization_id:
                return None
            return _invoice(row)

    def latest_open_invoice(self, organization_id: uuid.UUID) -> InvoiceRecord | None:
        with self._session() as s:
            row = s.execute(
                select(InvoiceRow)
                .where(InvoiceRow.organization_id == organization_id, InvoiceRow.status == "open")
                .order_by(InvoiceRow.created_at.desc())
                .limit(1)
            ).scalar_one_or_none()
            return _invoice(row) if row else None

    # --- organization / Connect ----------------------------------------------
    def get_organization(self, organization_id: uuid.UUID) -> BillingOrganizationRecord | None:
        with self._session() as s:
            row = s.get(OrganizationRow, organization_id)
            if row is None:
                return None
            return BillingOrganizationRecord(
                id=row.id,
                name=row.name,
                stripe_account_id=row.stripe_account_id,
                charges_enabled=row.stripe_charges_enabled,
                payouts_enabled=row.stripe_payouts_enabled,
            )

    def set_stripe_account(self, organization_id: uuid.UUID, account_id: str) -> str:
        """First writer wins; returns the stored account id."""
        with self._transaction() as s:
            row = s.get(OrganizationRow, organization_id, with_for_update=True)
            if row is None:
                return account_id
            if row.stripe_account_id is None:
                row.stripe_account_id = account_id
            return row.stripe_account_id

    def update_connect_status(self, account_id: str, *, charges: bool, payouts: bool) -> bool:
        with self._transaction() as s:
            result = s.execute(
                update(OrganizationRow)
                .where(OrganizationRow.stripe_account_id == account_id)
                .values(stripe_charges_enabled=charges, stripe_payouts_enabled=payouts)
            )
            return (result.rowcount or 0) > 0  # type: ignore[attr-defined]

    def admin_emails(self, organization_id: uuid.UUID) -> list[str]:
        with self._session() as s:
            return list(
                s.execute(
                    select(UserRow.email).where(
                        UserRow.organization_id == organization_id,
                        UserRow.role == "admin",
                        UserRow.is_active.is_(True),
                    )
                ).scalars()
            )
