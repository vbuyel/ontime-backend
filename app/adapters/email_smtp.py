import smtplib
from email.message import EmailMessage
from typing import Any

from app.domain.errors import DomainError, InvalidCredential
from app.domain.ports import CredentialConnector, Message, Notifier, Recipient, SenderCredential


def connect(host: str, port: int, user: str, password: str) -> smtplib.SMTP:
    smtp = smtplib.SMTP(host, port, timeout=10)
    try:
        smtp.starttls()
        smtp.login(user, password)
    except smtplib.SMTPException:
        smtp.close()
        raise
    return smtp


class SmtpNotifier(Notifier):
    """Sends through OnTime's relay from `sender`, or through the business's own SMTP account from its login."""

    def __init__(self, host: str, port: int, user: str, password: str, sender: str) -> None:
        self.relay = {"host": host, "port": port, "user": user, "password": password}
        self.sender = sender

    def send(self, sender: SenderCredential | None, recipient: Recipient, message: Message) -> None:
        if not recipient.email:
            return
        account = sender or self.relay
        email = EmailMessage()
        email["From"] = sender["user"] if sender else self.sender
        email["To"], email["Subject"] = recipient.email, message.subject
        if message.reply_to:
            email["Reply-To"] = message.reply_to
        email.set_content(message.text)
        try:
            with connect(**account) as smtp:
                smtp.send_message(email)
        except (OSError, smtplib.SMTPException) as error:
            raise DomainError(f"Почтовый сервер {account['host']} недоступен или отклонил письмо") from error


class SmtpConnector(CredentialConnector):
    """A business's own SMTP relay (STARTTLS). Form: host, port, user, password."""

    def connect(self, form: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        secret = {key: form[key] for key in ("host", "port", "user", "password")}
        self.test(secret)
        return f"{secret['host']}:{secret['user']}", secret

    def test(self, secret: dict[str, Any]) -> None:
        try:
            connect(**secret).quit()
        except smtplib.SMTPAuthenticationError as error:
            raise InvalidCredential("Почтовый сервер не принял логин или пароль") from error
        except (OSError, smtplib.SMTPException) as error:
            raise InvalidCredential("Не удалось подключиться к почтовому серверу, проверьте адрес и порт") from error
