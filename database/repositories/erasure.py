"""Shared building blocks of soft deletion and anonymisation (phase 4.3).

Every function runs inside the caller's session/transaction, so a delete and its
side effects (cancelled bookings, outbox events, deactivated accounts) commit — or
roll back — together.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import String, cast, delete, func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from database.models.booking import BookingRow
from database.models.customer import CustomerRow, OrganizationCustomerRow
from database.models.features import (
    NotificationPreferenceRow,
    TelegramBindingRow,
    TelegramLinkTokenRow,
)
from database.models.user import (
    EmailChangeTokenRow,
    PasswordResetTokenRow,
    RefreshTokenRow,
    UserRow,
)

from .booking import _is_live, _outbox


def cancel_active_bookings(
    s: Session,
    *conditions: ColumnElement[bool],
    now: datetime,
    cancelled_by: str,
    reason: str,
) -> list[uuid.UUID]:
    """Cancel every live booking that has not ended yet and matches *conditions*.

    Each cancellation writes the usual ``booking.cancelled`` outbox event, so clients
    and calendars are told through the regular delivery path.
    """
    rows = s.execute(
        select(BookingRow.id, BookingRow.organization_id)
        .where(*conditions, _is_live(), BookingRow.ends_at > now)
        .with_for_update()
    ).all()
    values = {"cancelled_at": now, "cancelled_by": cancelled_by, "cancellation_reason": reason}
    _mark_cancelled(s, [booking_id for booking_id, _ in rows], values)
    s.add_all(_outbox(booking_id, org_id, "booking.cancelled") for booking_id, org_id in rows)
    return [booking_id for booking_id, _ in rows]


def _mark_cancelled(s: Session, ids: list[uuid.UUID], values: dict[str, object]) -> None:
    if not ids:
        return
    s.execute(
        update(BookingRow)
        .where(BookingRow.id.in_(ids))
        .values(status="cancelled", **values)
        .execution_options(synchronize_session=False)
    )


def deactivate_users(s: Session, *conditions: ColumnElement[bool]) -> list[uuid.UUID]:
    """Disable accounts, free their e-mail, drop their sessions and pending tokens.

    The Telegram binding goes too: the user row survives (deactivated), so the
    ``ON DELETE CASCADE`` on the binding never fires.
    """
    placeholder = func.concat(
        "deleted-", func.replace(cast(UserRow.id, String), "-", ""), "@deleted.invalid"
    )
    deactivated = s.execute(
        update(UserRow)
        .where(*conditions)
        .values(is_active=False, email=placeholder)
        .returning(UserRow.id)
        .execution_options(synchronize_session=False)
    )
    user_ids = list(deactivated.scalars().all())
    if user_ids:
        _drop_credentials(s, user_ids)
    return user_ids


def _drop_credentials(s: Session, user_ids: list[uuid.UUID]) -> None:
    """Sessions are revoked; one-time tokens, chat bindings and preferences deleted."""
    s.execute(
        update(RefreshTokenRow)
        .where(RefreshTokenRow.user_id.in_(user_ids), RefreshTokenRow.revoked.is_(False))
        .values(revoked=True)
    )
    for model in (
        PasswordResetTokenRow,
        EmailChangeTokenRow,
        TelegramBindingRow,
        TelegramLinkTokenRow,
        NotificationPreferenceRow,
    ):
        s.execute(delete(model).where(model.user_id.in_(user_ids)))


def orphaned_customers(s: Session, customer_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """Profiles among *customer_ids* with no account and no organization link left."""
    if not customer_ids:
        return []
    has_account = select(UserRow.id).where(UserRow.customer_id == CustomerRow.id).exists()
    has_link = (
        select(OrganizationCustomerRow.customer_id)
        .where(OrganizationCustomerRow.customer_id == CustomerRow.id)
        .exists()
    )
    stmt = select(CustomerRow.id).where(
        CustomerRow.id.in_(customer_ids), CustomerRow.deleted_at.is_(None), ~has_account, ~has_link
    )
    return list(s.execute(stmt).scalars().all())


def anonymize_customers(s: Session, customer_ids: list[uuid.UUID], now: datetime) -> None:
    """Erase personal data of profiles but keep the rows (bookings/payments reference them).

    The phone becomes a unique placeholder, which also frees the real number.
    """
    if not customer_ids:
        return
    s.execute(
        update(CustomerRow)
        .where(CustomerRow.id.in_(customer_ids), CustomerRow.deleted_at.is_(None))
        .values(
            first_name="Deleted",
            last_name="Customer",
            email=None,
            phone=func.concat(
                "deleted-", func.left(func.replace(cast(CustomerRow.id, String), "-", ""), 16)
            ),
            deleted_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    s.execute(
        delete(OrganizationCustomerRow).where(OrganizationCustomerRow.customer_id.in_(customer_ids))
    )
