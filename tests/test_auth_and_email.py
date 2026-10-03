"""Unit tests for password hashing, e-mail templates and notification dispatch."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock

from services.auth.security import hash_password, verify_password
from services.email.models import EmailMessage, EmailTemplate
from services.email.service import EmailService
from services.notifications.service import NotificationService
from services.shared.events import DomainEvent


class MockEmailSender:
    def __init__(self) -> None:
        self.sent_messages: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> bool:
        self.sent_messages.append(message)
        return True


# ==============================================================================
# 1. Password Hashing & Bcrypt Tests
# ==============================================================================
def test_password_hashing():
    raw_password = "SuperSecretPassword123!"
    hashed = hash_password(raw_password)

    # Password must be hashed with bcrypt prefix
    assert hashed != raw_password
    assert hashed.startswith("$2b$") or hashed.startswith("$2a$")

    # Correct password matches
    assert verify_password(raw_password, hashed) is True

    # Wrong password fails
    assert verify_password("WrongPassword!", hashed) is False


# ==============================================================================
# 3. EmailService & Template Rendering Tests
# ==============================================================================
def test_email_service_templates_and_dispatch():
    sender = MockEmailSender()
    email_service = EmailService(sender)

    booking_info = {
        "booking_id": "b-12345",
        "customer_name": "Alice Johnson",
        "service_name": "Hair Styling",
        "personnel_name": "Master Stylist Bob",
        "date": "2026-10-15",
        "time": "14:30 UTC",
        "new_date": "2026-10-16",
        "new_time": "15:00 UTC",
    }

    # 1. Booking confirmation
    email_service.send_booking_notification(
        to_email="alice@example.com",
        booking_data=booking_info,
        template=EmailTemplate.BOOKING_CONFIRMED,
    )
    assert len(sender.sent_messages) == 1
    msg1 = sender.sent_messages[-1]
    assert msg1.to_email == "alice@example.com"
    assert "Booking Confirmed" in msg1.subject or "Booking Notification" in msg1.subject
    assert "Alice Johnson" in msg1.html_body
    assert "Hair Styling" in msg1.html_body
    assert "Master Stylist Bob" in msg1.html_body

    # 2. Booking cancellation
    email_service.send_booking_notification(
        to_email="alice@example.com",
        booking_data=booking_info,
        template=EmailTemplate.BOOKING_CANCELLED,
    )
    assert len(sender.sent_messages) == 2
    msg2 = sender.sent_messages[-1]
    assert "cancelled" in msg2.html_body.lower() or "cancellation" in msg2.subject.lower()

    # 3. Welcome email
    email_service.send_welcome_email("alice@example.com", "Alice")
    assert len(sender.sent_messages) == 3
    msg3 = sender.sent_messages[-1]
    assert "Welcome" in msg3.subject
    assert "Alice" in msg3.html_body

    # 4. Password reset email
    email_service.send_password_reset_email(
        "alice@example.com", "https://ontime.app/reset?token=xyz", 15
    )
    assert len(sender.sent_messages) == 4
    msg4 = sender.sent_messages[-1]
    assert "Password Reset" in msg4.subject
    assert "https://ontime.app/reset?token=xyz" in msg4.html_body


# ==============================================================================
# 4. NotificationService Dispatches Email on Domain Events
# ==============================================================================
def test_notification_service_dispatches_email_on_event():
    sender = MockEmailSender()
    email_service = EmailService(sender)

    mock_notif_store = MagicMock()
    mock_notif_store.add.return_value = {"id": uuid.uuid4()}

    mock_booking = MagicMock()
    mock_booking.id = "booking-99"
    mock_booking.customer_id = "customer-88"
    mock_booking.service_id = "Haircut"
    mock_booking.personnel_id = "Staff John"
    mock_booking.start = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)

    mock_bookings_svc = MagicMock()
    mock_bookings_svc.get.return_value = mock_booking

    mock_customer = MagicMock()
    mock_customer.first_name = "Jane"
    mock_customer.last_name = "Doe"
    mock_customer.email = "jane.doe@example.com"

    mock_customers_svc = MagicMock()
    mock_customers_svc.get.return_value = mock_customer

    notif_svc = NotificationService(
        store=mock_notif_store,
        email_service=email_service,
        bookings=mock_bookings_svc,
        customers=mock_customers_svc,
    )

    # Trigger booking.confirmed domain event
    event = DomainEvent(
        name="booking.confirmed",
        data={"booking_id": str(uuid.uuid4()), "organization_id": str(uuid.uuid4())},
        occurred_at=datetime.now(UTC),
        id=str(uuid.uuid4()),
    )

    notif_svc.handle(event)

    # Handling only RECORDS the notification and QUEUES the e-mail — no SMTP here.
    assert sender.sent_messages == []
    channels = [call.kwargs["channel"] for call in mock_notif_store.add.call_args_list]
    assert channels == ["internal", "email"]
    email_call = mock_notif_store.add.call_args_list[1]
    assert email_call.kwargs["status"] == "queued"
    assert email_call.kwargs["recipient"] == "jane.doe@example.com"
    assert email_call.kwargs["dedupe_key"] == f"{event.id}:email"

    # The worker later sends the queued row.
    row = {
        "id": uuid.uuid4(),
        "kind": event.name,
        "recipient": email_call.kwargs["recipient"],
        "template": email_call.kwargs["template"],
        "payload": email_call.kwargs["payload"],
    }
    notif_svc._send_queued(row)
    assert len(sender.sent_messages) == 1
    sent = sender.sent_messages[0]
    assert sent.to_email == "jane.doe@example.com"
    assert "Jane Doe" in sent.html_body


def test_invitation_email_contains_link():
    sender = MockEmailSender()
    EmailService(sender).send_invitation_email(
        "master@example.com", "https://ontime.app/accept-invitation?token=abc", 72
    )
    msg = sender.sent_messages[0]
    assert "https://ontime.app/accept-invitation?token=abc" in msg.html_body
    assert "72" in msg.html_body
