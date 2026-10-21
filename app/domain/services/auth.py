from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.entities import User
from app.domain.errors import DomainError, Unauthorized
from app.domain.ports import Message, Notifier, Recipient, TokenSigner

SESSION_TTL = timedelta(days=7)
RESET_TTL_SECONDS = 3600


class AuthService:
    def __init__(
        self, session: Session, notifier: Notifier, reset_signer: TokenSigner, jwt_secret: str, base_url: str
    ) -> None:
        self.session = session
        self.notifier = notifier
        self.reset_signer = reset_signer
        self.jwt_secret = jwt_secret
        self.base_url = base_url

    @staticmethod
    def hash_password(password: str) -> str:
        return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

    @staticmethod
    def _password_matches(password: str, password_hash: str) -> bool:
        return bcrypt.checkpw(password.encode(), password_hash.encode())

    def issue_token(self, user: User) -> str:
        payload = {"sub": str(user.id), "exp": datetime.now(UTC) + SESSION_TTL}
        return jwt.encode(payload, self.jwt_secret, algorithm="HS256")

    def user_from_token(self, token: str | None) -> User:
        try:
            user_id = int(jwt.decode(token or "", self.jwt_secret, algorithms=["HS256"])["sub"])
        except jwt.InvalidTokenError as error:
            raise Unauthorized from error
        user = self.session.get(User, user_id)
        if user is None:
            raise Unauthorized
        return user

    def _by_email(self, email: str) -> User | None:
        return self.session.scalar(select(User).filter_by(email=email))

    def login(self, email: str, password: str) -> User:
        user = self._by_email(email)
        if user is None or not self._password_matches(password, user.password_hash):
            raise Unauthorized("Неверный email или пароль")
        return user

    def request_reset(self, email: str) -> None:
        user = self._by_email(email)
        if user is None:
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
        if not user:
            raise DomainError("Ссылка недействительна или устарела")
        user.password_hash = self.hash_password(password)
        self.session.commit()
