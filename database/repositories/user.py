"""User accounts: registration, profile changes, closing an account."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from database.models.booking import BookingRow, DomainOutboxRow
from database.models.customer import CustomerRow
from database.models.organization import OrganizationRow
from database.models.user import EmailChangeTokenRow, RefreshTokenRow, UserRow
from services.auth.records import (
    BusinessRegistration,
    CustomerRegistration,
    NewEmailChange,
    UserRecord,
)
from services.auth.repository import AbstractUserRepository
from services.exceptions import ConflictError

from .base import BaseSqlRepository, to_record
from .erasure import anonymize_customers, cancel_active_bookings, deactivate_users
from .outbox import outbox_event
from .user_conflicts import account_conflicts


def user_record(row: UserRow, *, with_password: bool = False) -> UserRecord:
    password = row.hashed_password if with_password else None
    return to_record(UserRecord, row, hashed_password=password)


class SqlUserRepository(BaseSqlRepository, AbstractUserRepository):
    # --- accounts -------------------------------------------------------
    def create_business_account(self, new: BusinessRegistration) -> UserRecord:
        """Organization + admin user + ``user.registered`` / ``organization.registered``
        events, in ONE transaction."""
        with account_conflicts(), self._transaction() as s:
            s.add(_organization_row(new))
            s.flush()
            row = UserRow(
                id=new.user_id,
                organization_id=new.organization_id,
                email=new.email,
                hashed_password=new.hashed_password,
                role="admin",
            )
            s.add(row)
            s.flush()
            s.add(_registered_event(row, new.organization_name))
            s.add(_organization_registered(new))
            return user_record(row)

    def create_customer_account(self, new: CustomerRegistration) -> UserRecord:
        """Customer profile + customer user (+ ``user.registered``) in ONE transaction."""
        profile, row = _customer_rows(new)
        with account_conflicts(), self._transaction() as s:
            s.add(profile)
            s.flush()
            s.add(row)
            s.flush()
            s.add(_registered_event(row, new.first_name))
            return user_record(row)

    def get_by_id(self, user_id: uuid.UUID, with_password: bool = False) -> UserRecord | None:
        with self._session() as s:
            row = s.get(UserRow, user_id)
            return user_record(row, with_password=with_password) if row is not None else None

    def get_by_email(self, email: str) -> UserRecord | None:
        stmt = select(UserRow).where(UserRow.email == email.strip().lower())
        with self._session() as s:
            row = s.execute(stmt).scalars().first()
            return user_record(row, with_password=True) if row is not None else None

    def update_last_login(self, user_id: uuid.UUID) -> None:
        with self._transaction() as s:
            s.execute(
                update(UserRow).where(UserRow.id == user_id).values(last_login_at=datetime.now(UTC))
            )

    def update_password(self, user_id: uuid.UUID, hashed_password: str) -> None:
        with self._transaction() as s:
            s.execute(
                update(UserRow).where(UserRow.id == user_id).values(hashed_password=hashed_password)
            )

    def delete_account(self, user_id: uuid.UUID, now: datetime) -> bool:
        """Close an account (``DELETE /auth/me``); ``False`` if it is already closed.

        * the last active admin of an organization cannot leave (409) — the business
          has to be deleted instead;
        * a customer is erased (GDPR): live bookings are cancelled, the profile is
          anonymised; bookings and payments keep pointing at the anonymised row;
        * in every case the account is disabled, its e-mail freed, sessions revoked.
        """
        with self._transaction() as s:
            row = s.get(UserRow, user_id, with_for_update=True)
            if row is None or not row.is_active:
                return False
            if row.role == "admin":
                _ensure_another_admin(s, row)
            if row.role == "customer" and row.customer_id is not None:
                _erase_customer(s, row.customer_id, now)
            deactivate_users(s, UserRow.id == user_id)
            return True

    # --- e-mail change (confirmed from the new address) --------------------
    def add_email_change_token(self, new: NewEmailChange) -> None:
        with self._transaction() as s:
            # A newer request supersedes the older ones.
            s.execute(
                delete(EmailChangeTokenRow).where(
                    EmailChangeTokenRow.user_id == new.user_id, EmailChangeTokenRow.used.is_(False)
                )
            )
            s.add(EmailChangeTokenRow(**dataclasses.asdict(new)))

    def confirm_email_change(self, token_hash: str) -> UserRecord | None:
        """Apply a pending e-mail change; ``None`` for an unknown / used / expired token.

        Atomic: the token is consumed, the user (and, for customers, the profile used
        for booking e-mails) gets the new address, and every session is revoked.
        """
        with account_conflicts(), self._transaction() as s:
            token = _pending_email_change(s, token_hash)
            user = s.get(UserRow, token.user_id, with_for_update=True) if token else None
            if token is None or user is None or not user.is_active:
                return None
            token.used = True
            _switch_email(s, user, token.new_email)
            s.flush()
            return user_record(user)


# --- helpers (inside the caller's transaction) ---------------------------------
def _customer_rows(new: CustomerRegistration) -> tuple[CustomerRow, UserRow]:
    profile = CustomerRow(
        id=new.customer_id,
        first_name=new.first_name,
        last_name=new.last_name,
        phone=new.phone,
        email=new.email,
    )
    user = UserRow(
        id=new.user_id,
        customer_id=new.customer_id,
        email=new.email,
        hashed_password=new.hashed_password,
        role="customer",
    )
    return profile, user


def _organization_row(new: BusinessRegistration) -> OrganizationRow:
    return OrganizationRow(
        id=new.organization_id,
        name=new.organization_name,
        timezone=new.timezone,
        address=new.address,
        legal_form=new.legal_form,
        unp=new.unp,
        legal_address=new.legal_address,
        registration_date=new.registration_date,
    )


def _registered_event(row: UserRow, display_name: str) -> DomainOutboxRow:
    """``user.registered`` (welcome e-mail) — committed atomically with the account."""
    org = str(row.organization_id) if row.organization_id else None
    return outbox_event(
        aggregate_type="user",
        aggregate_id=row.id,
        organization_id=row.organization_id,
        event_type="user.registered",
        payload={"user_id": str(row.id), "organization_id": org, "email": row.email,
                 "name": display_name},
    )


def _organization_registered(new: BusinessRegistration) -> DomainOutboxRow:
    return outbox_event(
        aggregate_type="organization",
        aggregate_id=new.organization_id,
        organization_id=new.organization_id,
        event_type="organization.registered",
        payload={
            "organization_id": str(new.organization_id),
            "email": new.email,
            "name": new.organization_name,
        },
    )


def _ensure_another_admin(s: Session, row: UserRow) -> None:
    others = s.execute(
        select(UserRow.id)
        .where(
            UserRow.organization_id == row.organization_id,
            UserRow.role == "admin",
            UserRow.is_active.is_(True),
            UserRow.id != row.id,
        )
        .limit(1)
    ).first()
    if others is None:
        raise ConflictError(
            "You are the last administrator of the organization; delete the organization instead"
        )


def _erase_customer(s: Session, customer_id: uuid.UUID, now: datetime) -> None:
    cancel_active_bookings(
        s,
        BookingRow.customer_id == customer_id,
        now=now,
        cancelled_by="customer",
        reason="account_deleted",
    )
    anonymize_customers(s, [customer_id], now)


def _pending_email_change(s: Session, token_hash: str) -> EmailChangeTokenRow | None:
    return s.execute(
        select(EmailChangeTokenRow)
        .where(
            EmailChangeTokenRow.token_hash == token_hash,
            EmailChangeTokenRow.used.is_(False),
            EmailChangeTokenRow.expires_at > datetime.now(UTC),
        )
        .with_for_update()
    ).scalar_one_or_none()


def _switch_email(s: Session, user: UserRow, new_email: str) -> None:
    """New sign-in address (and booking address of a customer); every session ends."""
    user.email = new_email
    user.sessions_valid_after = datetime.now(UTC)
    if user.customer_id is not None:
        profile = update(CustomerRow).where(CustomerRow.id == user.customer_id)
        s.execute(profile.values(email=new_email))
    s.execute(
        update(RefreshTokenRow)
        .where(RefreshTokenRow.user_id == user.id, RefreshTokenRow.revoked.is_(False))
        .values(revoked=True)
    )
