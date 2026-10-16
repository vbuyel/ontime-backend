"""E-mail rendering service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from collections.abc import Mapping

from services.email.models import EmailTemplate
from services.shared.base_service import BaseService


class AbstractEmailService(BaseService):
    """E-mail rendering use cases. Implemented by ``services.email.service.EmailService``."""

    @abstractmethod
    def send_booking_notification(
        self, to_email: str, booking_data: dict, template: EmailTemplate
    ) -> bool: ...

    @abstractmethod
    def send_welcome_email(self, to_email: str, user_name: str) -> bool: ...

    @abstractmethod
    def send_password_reset_email(
        self, to_email: str, reset_link: str, expiry_minutes: int = 15
    ) -> bool: ...

    @abstractmethod
    def send_invitation_email(
        self, to_email: str, accept_link: str, expiry_hours: int = 72
    ) -> bool: ...

    @abstractmethod
    def send_email_change_email(
        self, to_email: str, confirm_link: str, expiry_hours: int = 24
    ) -> bool: ...

    @abstractmethod
    def send_templated(
        self, template: EmailTemplate, to_email: str, context: Mapping[str, object]
    ) -> bool:
        """Render and send a queued message (used by the notification worker)."""

    @abstractmethod
    def send_notice(self, to_email: str, subject: str, message: str) -> bool: ...
