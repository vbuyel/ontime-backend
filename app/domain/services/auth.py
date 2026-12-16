from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.entities import User
from app.domain.errors import Conflict, DomainError, Unauthorized
from app.domain.ports import Message, Notifier, Recipient, TokenSigner

SESSION_TTL = timedelta(days=7)
RESET_TTL_SECONDS = 3600
EMAIL_TAKEN = "Пользователь с таким email уже зарегистрирован"


class AuthService:
    def __init__(
        self,
        session: Session,
        notifier: Notifier,
        reset_signer: TokenSigner,
        change_signer: TokenSigner,
        jwt_secret: str,
        base_url: str,
    ) -> None:
        self.session = session
        self.notifier = notifier
        self.reset_signer = reset_signer
        self.change_signer = change_signer
        self.jwt_secret = jwt_secret
        self.base_url = base_url

    @staticmethod
    def hash_password(password: str) -> str:
        return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

    @staticmethod
    def _password_matches(password: str, password_hash: str) -> bool:
        try:
            return bcrypt.checkpw(password.encode(), password_hash.encode())
        except ValueError:
            return False

    def issue_token(self, user: User) -> str:
        payload = {"sub": str(user.id), "exp": datetime.now(UTC) + SESSION_TTL, "token_version": user.token_version}
        return jwt.encode(payload, self.jwt_secret, algorithm="HS256")

    def user_from_token(self, token: str | None) -> User:
        try:
            payload = jwt.decode(
                token or "", self.jwt_secret, algorithms=["HS256"], options={"require": ["sub", "exp"]}
            )
            user_id = int(payload["sub"])
        except (jwt.InvalidTokenError, TypeError, ValueError) as error:
            raise Unauthorized from error
        version = payload.get("token_version", 0)
        user = self.session.get(User, user_id)
        if (
            user is None
            or not user.is_active
            or user.deleted_at is not None
            or type(version) is not int
            or version != user.token_version
        ):
            raise Unauthorized
        return user

    def _revoke_sessions(self, user: User) -> None:
        self.session.execute(update(User).where(User.id == user.id).values(token_version=User.token_version + 1))
        self.session.refresh(user, ["token_version"])

    def logout_all(self, user: User) -> None:
        self._revoke_sessions(user)
        self.session.commit()

    def _by_email(self, email: str) -> User | None:
        return self.session.scalar(select(User).filter_by(email=email))

    def login(self, email: str, password: str) -> User:
        user = self._by_email(email)
        if (
            user is None
            or not user.is_active
            or user.deleted_at is not None
            or not self._password_matches(password, user.password_hash)
        ):
            raise Unauthorized("Неверный email или пароль")
        return user

    def request_reset(self, email: str) -> None:
        user = self._by_email(email)
        if user is None or user.deleted_at is not None:
            return
        link = f"{self.base_url}/reset?token={self.reset_signer.dumps({'u': user.id})}"
        self.notifier.send(
            None,
            Recipient(email=user.email),
            Message(
                subject="Восстановление пароля OnTime",
                text=f"Чтобы задать новый пароль, перейдите по ссылке (действует 1 час): {link}",
            ),
        )

    def reset(self, token: str, password: str) -> None:
        payload = self.reset_signer.loads(token, max_age=RESET_TTL_SECONDS)
        user = payload and self.session.get(User, payload["u"])
        if not user or user.deleted_at is not None:
            raise DomainError("Ссылка недействительна или устарела")
        user.password_hash = self.hash_password(password)
        self._revoke_sessions(user)
        self.session.commit()

    def request_change(self, user: User, current_password: str, email: str | None, password: str | None) -> None:
        """Mails a confirmation link to the current address; nothing changes until it is opened."""
        if not self._password_matches(current_password, user.password_hash):
            raise DomainError("Неверный текущий пароль")
        email = email if email and email.lower() != user.email.lower() else None
        if not email and not password:
            raise DomainError("Укажите новый email или новый пароль")
        if email and self._by_email(email):
            raise Conflict(EMAIL_TAKEN)
        # the old email and hash make the link single-use: once applied, they no longer match
        payload = {"u": user.id, "email": user.email, "hash": user.password_hash}
        changes = []
        if email:
            payload["new_email"] = email
            changes.append(f"email будет изменён на {email}")
        if password:
            payload["new_hash"] = self.hash_password(password)
            changes.append("пароль будет изменён")
        link = f"{self.base_url}/confirm-change?token={self.change_signer.dumps(payload)}"
        self.notifier.send(
            None,
            Recipient(email=user.email),
            Message(
                subject="Подтвердите изменение данных входа OnTime",
                text=(
                    f"В настройках OnTime запрошено изменение данных входа: {', '.join(changes)}. "
                    f"Чтобы подтвердить, перейдите по ссылке (действует 1 час): {link}\n"
                    "Если это были не вы, не переходите по ссылке и смените пароль."
                ),
            ),
        )

    def confirm_change(self, token: str) -> None:
        payload = self.change_signer.loads(token, max_age=RESET_TTL_SECONDS)
        user = payload and self.session.get(User, payload["u"])
        if (
            not user
            or user.deleted_at is not None
            or (user.email, user.password_hash)
            != (
                payload["email"],
                payload["hash"],
            )
        ):
            raise DomainError("Ссылка недействительна или устарела")
        user.email = payload.get("new_email", user.email)
        user.password_hash = payload.get("new_hash", user.password_hash)
        try:
            if "new_hash" in payload:
                self._revoke_sessions(user)
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            raise Conflict(EMAIL_TAKEN) from error
