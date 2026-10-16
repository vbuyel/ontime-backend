"""E-mail transport port."""
from __future__ import annotations

from abc import ABC, abstractmethod

from .models import EmailMessage


class EmailSender(ABC):
    @abstractmethod
    def send(self, message: EmailMessage) -> bool:
        """Send an email message. Returns True on success, False on failure."""
