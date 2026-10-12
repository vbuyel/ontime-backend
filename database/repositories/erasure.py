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
    if not rows:
        return []
    ids = [booking_id for booking_id, _ in rows]
    s.execute(
        update(BookingRow)
        .where(BookingRow.id.in_(ids))
        .values(
            status="cancelled",
            cancelled_at=now,
            cancelled_by=cancelled_by,
            cancellation_reason=reason,
        )
        .execution_options(synchronize_session=False)
    )
    for booking_id, organization_id in rows:
        s.add(_outbox(booking_id, organization_id, "booking.cancelled"))
    return ids


def deactivate_users(s: Session, *conditions: ColumnElement[bool]) -> list[uuid.UUID]:
    """Disable accounts, free their e-mail, drop their sessions and pending tokens.

    The Telegram binding goes too: the user row survives (deactivated), so the
    ``ON DELETE CASCADE`` on the binding never fires.
    """
    placeholder = func.concat(
        "deleted-", func.replace(cast(UserRow.id, String), "-", ""), "@deleted.invalid"
    )
    user_ids = list(
        s.execute(
            update(UserRow)
            .where(*conditions)
            .values(is_active=False, email=placeholder)
            .returning(UserRow.id)
            .execution_options(synchronize_session=False)
        )
        .scalars()
        .all()
    )
    if user_ids:
        s.execute(
            update(RefreshTokenRow)
            .where(RefreshTokenRow.user_id.in_(user_ids), RefreshTokenRow.revoked.is_(False))
            .values(revoked=True)
        )
        s.execute(delete(PasswordResetTokenRow).where(PasswordResetTokenRow.user_id.in_(user_ids)))
        s.execute(delete(EmailChangeTokenRow).where(EmailChangeTokenRow.user_id.in_(user_ids)))
        s.execute(delete(TelegramBindingRow).where(TelegramBindingRow.user_id.in_(user_ids)))
        s.execute(delete(TelegramLinkTokenRow).where(TelegramLinkTokenRow.user_id.in_(user_ids)))
        s.execute(
            delete(NotificationPreferenceRow).where(NotificationPreferenceRow.user_id.in_(user_ids))
        )
    return user_ids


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
    return list(
        s.execute(
            select(CustomerRow.id).where(
                CustomerRow.id.in_(customer_ids),
                CustomerRow.deleted_at.is_(None),
                ~has_account,
                ~has_link,
            )
        )
        .scalars()
        .all()
    )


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
            phone=func.concat("deleted-", func.left(func.replace(cast(CustomerRow.id, String), "-", ""), 16)),
            deleted_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    s.execute(
        delete(OrganizationCustomerRow).where(OrganizationCustomerRow.customer_id.in_(customer_ids))
    )
