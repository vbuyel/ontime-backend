"""User repository implementation."""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from psycopg.errors import UniqueViolation
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError

from database.models.booking import BookingRow
from database.models.customer import CustomerRow
from database.models.organization import OrganizationRow
from database.models.user import (
    EmailChangeTokenRow,
    InvitationRow,
    PasswordResetTokenRow,
    RefreshTokenRow,
    UserRow,
)
from services.exceptions import ConflictError, NotFoundError

from .base import BaseSqlRepository
from .erasure import anonymize_customers, cancel_active_bookings, deactivate_users
from .outbox import outbox_event


def _conflict_from(exc: IntegrityError) -> ConflictError | None:
    """Map a unique violation to a user-facing ``ConflictError`` (else ``None``)."""
    if not isinstance(exc.orig, UniqueViolation):
        return None
    constraint = getattr(exc.orig.diag, "constraint_name", None) or ""
    if "email" in constraint:
        return ConflictError("Email already registered")
    if "phone" in constraint:
        return ConflictError("A customer with this phone already exists")
    if "personnel" in constraint:
        return ConflictError("This personnel member already has an account")
    return ConflictError("Resource already exists")


class SqlUserRepository(BaseSqlRepository):
    """PostgreSQL repository for the User aggregate (accounts, sessions, invitations)."""

    @staticmethod
    def _user_dict(row: UserRow, *, with_password: bool = False) -> dict:
        data = {
            "id": row.id,
            "organization_id": row.organization_id,
            "customer_id": row.customer_id,
            "personnel_id": row.personnel_id,
            "email": row.email,
            "role": row.role,
            "is_active": row.is_active,
            "last_login_at": row.last_login_at,
            "sessions_valid_after": row.sessions_valid_after,
            "created_at": row.created_at,
        }
        if with_password:
            data["hashed_password"] = row.hashed_password
        return data

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------
    def add(
        self,
        user_id: uuid.UUID,
        organization_id: uuid.UUID | None,
        email: str,
        hashed_password: str,
        role: str = "staff",
        customer_id: uuid.UUID | None = None,
        personnel_id: uuid.UUID | None = None,
    ) -> dict:
        row = UserRow(
            id=user_id,
            organization_id=organization_id,
            customer_id=customer_id,
            personnel_id=personnel_id,
            email=email,
            hashed_password=hashed_password,
            role=role,
        )
        try:
            with self._transaction() as s:
                s.add(row)
                s.flush()
                return self._user_dict(row)
        except IntegrityError as exc:
            conflict = _conflict_from(exc)
            if conflict:
                raise conflict from exc
            raise

    def create_business_account(
        self,
        user_id: uuid.UUID,
        organization_id: uuid.UUID,
        organization_name: str,
        timezone: str,
        email: str,
        hashed_password: str,
        address: dict | None = None,
        legal_form: str | None = None,
        unp: str | None = None,
        legal_address: dict | None = None,
        registration_date: date | None = None,
    ) -> dict:
        try:
            with self._transaction() as s:
                s.add(
                    OrganizationRow(
                        id=organization_id,
                        name=organization_name,
                        timezone=timezone,
                        address=address,
                        legal_form=legal_form,
                        unp=unp,
                        legal_address=legal_address,
                        registration_date=registration_date,
                    )
                )
                s.flush()
                row = UserRow(
                    id=user_id,
                    organization_id=organization_id,
                    email=email,
                    hashed_password=hashed_password,
                    role="admin",
                )
                s.add(row)
                s.flush()
                s.add(self._registered_event(row, organization_name))
                s.add(
                    outbox_event(
                        aggregate_type="organization",
                        aggregate_id=organization_id,
                        organization_id=organization_id,
                        event_type="organization.registered",
                        payload={
                            "organization_id": str(organization_id),
                            "email": email,
                            "name": organization_name,
                        },
                    )
                )
                return self._user_dict(row)
        except IntegrityError as exc:
            conflict = _conflict_from(exc)
            if conflict:
                raise conflict from exc
            raise

    @staticmethod
    def _registered_event(row: UserRow, display_name: str):
        """``user.registered`` (welcome e-mail) — committed atomically with the account."""
        return outbox_event(
            aggregate_type="user",
            aggregate_id=row.id,
            organization_id=row.organization_id,
            event_type="user.registered",
            payload={
                "user_id": str(row.id),
                "organization_id": str(row.organization_id) if row.organization_id else None,
                "email": row.email,
                "name": display_name,
            },
        )

    def create_customer_account(
        self,
        user_id: uuid.UUID,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str,
        hashed_password: str,
    ) -> dict:
        try:
            with self._transaction() as s:
                s.add(
                    CustomerRow(
                        id=customer_id,
                        first_name=first_name,
                        last_name=last_name,
                        phone=phone,
                        email=email,
                    )
                )
                s.flush()
                row = UserRow(
                    id=user_id,
                    organization_id=None,
                    customer_id=customer_id,
                    email=email,
                    hashed_password=hashed_password,
                    role="customer",
                )
                s.add(row)
                s.flush()
                s.add(self._registered_event(row, first_name))
                return self._user_dict(row)
        except IntegrityError as exc:
            conflict = _conflict_from(exc)
            if conflict:
                raise conflict from exc
            raise

    def get_by_id(self, user_id: uuid.UUID, with_password: bool = False) -> dict | None:
        with self._session() as s:
            row = s.get(UserRow, user_id)
            return self._user_dict(row, with_password=with_password) if row is not None else None

    def get_by_email(self, email: str) -> dict | None:
        with self._session() as s:
            stmt = select(UserRow).where(UserRow.email == email.strip().lower())
            row = s.execute(stmt).scalars().first()
            return self._user_dict(row, with_password=True) if row is not None else None

    def update_last_login(self, user_id: uuid.UUID) -> None:
        with self._transaction() as s:
            row = s.get(UserRow, user_id)
            if row:
                row.last_login_at = datetime.now(UTC)

    def update_password(self, user_id: uuid.UUID, hashed_password: str) -> None:
        with self._transaction() as s:
            row = s.get(UserRow, user_id)
            if row:
                row.hashed_password = hashed_password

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
                        "You are the last administrator of the organization; "
                        "delete the organization instead"
                    )
            if row.role == "customer" and row.customer_id is not None:
                cancel_active_bookings(
                    s,
                    BookingRow.customer_id == row.customer_id,
                    now=now,
                    cancelled_by="customer",
                    reason="account_deleted",
                )
                anonymize_customers(s, [row.customer_id], now)
            deactivate_users(s, UserRow.id == user_id)
            return True

    # ------------------------------------------------------------------
    # E-mail change (confirmed from the new address)
    # ------------------------------------------------------------------
    def add_email_change_token(
        self,
        token_id: uuid.UUID,
        user_id: uuid.UUID,
        new_email: str,
        token_hash: str,
        expires_at: datetime,
    ) -> None:
        with self._transaction() as s:
            # A newer request supersedes the older ones.
            s.execute(
                delete(EmailChangeTokenRow).where(
                    EmailChangeTokenRow.user_id == user_id, EmailChangeTokenRow.used.is_(False)
                )
            )
            s.add(
                EmailChangeTokenRow(
                    id=token_id,
                    user_id=user_id,
                    new_email=new_email,
                    token_hash=token_hash,
                    expires_at=expires_at,
                )
            )

    def confirm_email_change(self, token_hash: str) -> dict | None:
        """Apply a pending e-mail change; ``None`` for an unknown / used / expired token.

        Atomic: the token is consumed, the user (and, for customers, the profile used
        for booking e-mails) gets the new address, and every session is revoked.
        """
        try:
            with self._transaction() as s:
                token = s.execute(
                    select(EmailChangeTokenRow)
                    .where(
                        EmailChangeTokenRow.token_hash == token_hash,
                        EmailChangeTokenRow.used.is_(False),
                        EmailChangeTokenRow.expires_at > datetime.now(UTC),
                    )
                    .with_for_update()
                ).scalar_one_or_none()
                if token is None:
                    return None
                user = s.get(UserRow, token.user_id, with_for_update=True)
                if user is None or not user.is_active:
                    return None
                token.used = True
                user.email = token.new_email
                user.sessions_valid_after = datetime.now(UTC)
                if user.customer_id is not None:
                    s.execute(
                        update(CustomerRow)
                        .where(CustomerRow.id == user.customer_id)
                        .values(email=token.new_email)
                    )
                s.execute(
                    update(RefreshTokenRow)
                    .where(RefreshTokenRow.user_id == user.id, RefreshTokenRow.revoked.is_(False))
                    .values(revoked=True)
                )
                s.flush()
                return self._user_dict(user)
        except IntegrityError as exc:
            conflict = _conflict_from(exc)
            if conflict:
                raise conflict from exc
            raise

    # ------------------------------------------------------------------
    # Refresh tokens
    # ------------------------------------------------------------------
    @staticmethod
    def _refresh_dict(row: RefreshTokenRow) -> dict:
        return {
            "id": row.id,
            "user_id": row.user_id,
            "token_hash": row.token_hash,
            "expires_at": row.expires_at,
            "revoked": row.revoked,
            "created_at": row.created_at,
        }

    def add_refresh_token(
        self, token_id: uuid.UUID, user_id: uuid.UUID, token_hash: str, expires_at: datetime
    ) -> dict:
        row = RefreshTokenRow(
            id=token_id,
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return self._refresh_dict(row)

    def get_refresh_token(self, token_hash: str) -> dict | None:
        """Return the row regardless of revoked/expired state (reuse detection needs it)."""
        with self._session() as s:
            stmt = select(RefreshTokenRow).where(RefreshTokenRow.token_hash == token_hash)
            row = s.execute(stmt).scalars().first()
            return self._refresh_dict(row) if row is not None else None

    def revoke_refresh_token(self, token_id: uuid.UUID) -> bool:
        with self._transaction() as s:
            result = s.execute(
                update(RefreshTokenRow)
                .where(RefreshTokenRow.id == token_id, RefreshTokenRow.revoked.is_(False))
                .values(revoked=True)
                .returning(RefreshTokenRow.id)
            )
            return result.first() is not None

    def revoke_user_tokens(self, user_id: uuid.UUID) -> None:
        """Revoke every refresh token and cut off the access tokens issued so far."""
        with self._transaction() as s:
            s.execute(
                update(UserRow)
                .where(UserRow.id == user_id)
                .values(sessions_valid_after=datetime.now(UTC))
            )
            stmt = (
                update(RefreshTokenRow)
                .where(
                    RefreshTokenRow.user_id == user_id,
                    RefreshTokenRow.revoked.is_(False),
                )
                .values(revoked=True)
            )
            s.execute(stmt)

    # ------------------------------------------------------------------
    # Password reset tokens
    # ------------------------------------------------------------------
    def add_password_reset_token(
        self, token_id: uuid.UUID, user_id: uuid.UUID, token_hash: str, expires_at: datetime
    ) -> dict:
        row = PasswordResetTokenRow(
            id=token_id,
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return {
                "id": row.id,
                "user_id": row.user_id,
                "token_hash": row.token_hash,
                "expires_at": row.expires_at,
                "used": row.used,
                "created_at": row.created_at,
            }

    def get_password_reset_token(self, token_hash: str) -> dict | None:
        with self._session() as s:
            stmt = select(PasswordResetTokenRow).where(
                PasswordResetTokenRow.token_hash == token_hash,
                PasswordResetTokenRow.used.is_(False),
                PasswordResetTokenRow.expires_at > datetime.now(UTC),
            )
            row = s.execute(stmt).scalars().first()
            if row is None:
                return None
            return {
                "id": row.id,
                "user_id": row.user_id,
                "token_hash": row.token_hash,
                "expires_at": row.expires_at,
                "used": row.used,
                "created_at": row.created_at,
            }

    def mark_reset_token_used(self, token_id: uuid.UUID) -> bool:
        """Atomically consume the token; ``False`` if it was already used."""
        with self._transaction() as s:
            result = s.execute(
                update(PasswordResetTokenRow)
                .where(PasswordResetTokenRow.id == token_id, PasswordResetTokenRow.used.is_(False))
                .values(used=True)
                .returning(PasswordResetTokenRow.id)
            )
            return result.first() is not None

    # ------------------------------------------------------------------
    # Housekeeping
    # ------------------------------------------------------------------
    def purge_expired_tokens(self, grace: timedelta = timedelta(days=1)) -> dict[str, int]:
        """Delete dead tokens.

        Refresh tokens are kept until ``expires_at`` even when revoked — a revoked
        token that is replayed is how theft is detected (reuse detection) — and only
        then removed after *grace*. Reset tokens are single-use, so used ones go at once.
        """
        cutoff = datetime.now(UTC) - grace
        with self._transaction() as s:
            refresh = s.execute(
                delete(RefreshTokenRow).where(RefreshTokenRow.expires_at < cutoff)
            )
            reset = s.execute(
                delete(PasswordResetTokenRow).where(
                    or_(
                        PasswordResetTokenRow.expires_at < cutoff,
                        PasswordResetTokenRow.used.is_(True),
                    )
                )
            )
            email_change = s.execute(
                delete(EmailChangeTokenRow).where(
                    or_(
                        EmailChangeTokenRow.expires_at < cutoff,
                        EmailChangeTokenRow.used.is_(True),
                    )
                )
            )
            return {
                "refresh_tokens": refresh.rowcount or 0,  # type: ignore[attr-defined]
                "password_reset_tokens": reset.rowcount or 0,  # type: ignore[attr-defined]
                "email_change_tokens": email_change.rowcount or 0,  # type: ignore[attr-defined]
            }

    # ------------------------------------------------------------------
    # Invitations
    # ------------------------------------------------------------------
    @staticmethod
    def _invitation_dict(row: InvitationRow) -> dict:
        return {
            "id": row.id,
            "organization_id": row.organization_id,
            "email": row.email,
            "role": row.role,
            "personnel_id": row.personnel_id,
            "token_hash": row.token_hash,
            "expires_at": row.expires_at,
            "accepted_at": row.accepted_at,
            "created_at": row.created_at,
        }

    def add_invitation(
        self,
        invitation_id: uuid.UUID,
        organization_id: uuid.UUID,
        email: str,
        personnel_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> dict:
        row = InvitationRow(
            id=invitation_id,
            organization_id=organization_id,
            email=email,
            role="staff",
            personnel_id=personnel_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return self._invitation_dict(row)

    def get_invitation(self, token_hash: str) -> dict | None:
        with self._session() as s:
            stmt = select(InvitationRow).where(InvitationRow.token_hash == token_hash)
            row = s.execute(stmt).scalars().first()
            return self._invitation_dict(row) if row is not None else None

    def accept_invitation(
        self, invitation_id: uuid.UUID, user_id: uuid.UUID, hashed_password: str
    ) -> dict:
        try:
            with self._transaction() as s:
                invitation = s.execute(
                    select(InvitationRow).where(InvitationRow.id == invitation_id).with_for_update()
                ).scalar_one_or_none()
                if invitation is None:
                    raise NotFoundError("Invitation not found")
                if invitation.accepted_at is not None:
                    raise ConflictError("Invitation already accepted")
                invitation.accepted_at = datetime.now(UTC)
                row = UserRow(
                    id=user_id,
                    organization_id=invitation.organization_id,
                    personnel_id=invitation.personnel_id,
                    email=invitation.email,
                    hashed_password=hashed_password,
                    role=invitation.role,
                )
                s.add(row)
                s.flush()
                return self._user_dict(row)
        except IntegrityError as exc:
            conflict = _conflict_from(exc)
            if conflict:
                raise conflict from exc
            raise
