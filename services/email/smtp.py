"""SMTP email sender implementation."""
from __future__ import annotations

import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from core.config import settings
from core.privacy import email_fingerprint, scrub_emails
from services.logging import get_logger

from .models import EmailMessage

log = get_logger(__name__)

class SmtpEmailSender:
    def __init__(self) -> None:
        self.host = settings.smtp_host
        self.port = settings.smtp_port
        self.username = settings.smtp_username
        self.password = settings.smtp_password
        self.from_email = settings.smtp_from_email
        self.use_tls = settings.smtp_use_tls
        self.use_ssl = settings.smtp_use_ssl or self.port == 465
        self.timeout = settings.smtp_timeout

    def send(self, message: EmailMessage) -> bool:
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = message.subject
            msg["From"] = self.from_email
            msg["To"] = message.to_email
            
            if message.text_body:
                part1 = MIMEText(message.text_body, "plain")
                msg.attach(part1)
                
            part2 = MIMEText(message.html_body, "html")
            msg.attach(part2)
            
            server_ctx: smtplib.SMTP
            if self.use_ssl:
                server_ctx = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout)
            else:
                server_ctx = smtplib.SMTP(self.host, self.port, timeout=self.timeout)

            with server_ctx as server:
                if self.use_tls and not self.use_ssl:
                    server.starttls()
                if self.username and self.password:
                    server.login(self.username, self.password)
                server.send_message(msg)
                
            log.info("email.smtp_sent", recipient=email_fingerprint(message.to_email))
            return True
        except Exception as e:
            log.error(
                "email.smtp_failed",
                error=scrub_emails(str(e)),
                recipient=email_fingerprint(message.to_email),
            )
            return False
