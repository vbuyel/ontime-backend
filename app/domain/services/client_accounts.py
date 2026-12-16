from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.entities import CallbackRequest, Client, User
from app.domain.errors import Conflict, Unauthorized
from app.domain.services.auth import EMAIL_TAKEN, AuthService

UPDATABLE_FIELDS = frozenset({"first_name", "last_name", "phone"})


class ClientAccountService:
    """Lifecycle of a client account (`users` row without an organization)."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def signup(self, email: str, password: str, first_name: str, last_name: str, phone: str) -> User:
        if self.session.scalar(select(User.id).filter_by(email=email)):
            raise Conflict(EMAIL_TAKEN)
        user = User(
            email=email,
            password_hash=AuthService.hash_password(password),
            first_name=first_name,
            last_name=last_name,
            phone=phone,
        )
        self.session.add(user)
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            raise Conflict(EMAIL_TAKEN) from error
        self.session.refresh(user)
        return user

    def login(self, email: str, password: str) -> User:
        user = self.session.scalar(select(User).filter_by(email=email))
        if (
            user is None
            or user.deleted_at is not None
            or user.organization is not None
            or not AuthService._password_matches(password, user.password_hash)
        ):
            raise Unauthorized("Неверный email или пароль")
        return user

    def update(self, user: User, changes: dict[str, Any]) -> User:
        for field, value in changes.items():
            if field in UPDATABLE_FIELDS:
                setattr(user, field, value)
        self.session.commit()
        self.session.refresh(user)
        return user

    def delete(self, user: User) -> None:
        """Anonymizes the client account and all linked CRM profiles per TZ 4.1.5.4."""
        now = datetime.now(UTC)
        profiles = list(self.session.scalars(select(Client).filter_by(user_id=user.id)))

        org_phones: dict[int, set[str]] = {}
        for profile in profiles:
            phones = org_phones.setdefault(profile.organization_id, set())
            if profile.phone:
                phones.add(profile.phone)
            if user.phone:
                phones.add(user.phone)
            profile.name = "Удалённый клиент"
            profile.phone = None
            profile.email = None
            profile.telegram_chat_id = None
            profile.unsubscribed_at = profile.unsubscribed_at or now
            profile.deleted_at = now

        for org_id, phones in org_phones.items():
            if phones:
                self.session.execute(
                    delete(CallbackRequest).where(
                        CallbackRequest.organization_id == org_id,
                        CallbackRequest.phone.in_(phones),
                    )
                )

        user.email = f"deleted-{user.id}@invalid"
        user.first_name = ""
        user.last_name = ""
        user.phone = None
        user.password_hash = "!"
        user.deleted_at = now
        self.session.commit()
