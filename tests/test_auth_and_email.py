"""Unit and integration tests for Authentication and Email Notifications."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from main import app
from services.auth.models import (
    PasswordReset,
    PasswordResetRequest,
    TokenRefresh,
    UserCreate,
    UserLogin,
)
from services.auth.security import decode_token, hash_password, verify_password
from services.auth.service import AuthService
from services.email.models import EmailMessage, EmailTemplate
from services.email.service import EmailService
from services.exceptions import ConflictError, ValidationError
from services.notifications.service import NotificationService
from services.shared.events import DomainEvent


# ==============================================================================
# In-Memory User Store (Implements UserStore protocol for testing)
# ==============================================================================
class InMemoryUserStore:
    def __init__(self) -> None:
        self.users: dict[uuid.UUID, dict] = {}
        self.refresh_tokens: dict[str, dict] = {}
        self.reset_tokens: dict[str, dict] = {}

    def add(
        self,
        user_id: uuid.UUID,
        organization_id: uuid.UUID,
        email: str,
        hashed_password: str,
        role: str = "staff",
    ) -> dict:
        row = {
            "id": user_id,
            "organization_id": organization_id,
            "email": email,
            "hashed_password": hashed_password,
            "role": role,
            "is_active": True,
            "last_login_at": None,
            "created_at": datetime.now(UTC),
        }
        self.users[user_id] = row
        return row

    def get_by_id(self, user_id: uuid.UUID) -> dict | None:
        return self.users.get(user_id)

    def get_by_email(self, email: str) -> dict | None:
        for u in self.users.values():
            if u["email"].lower() == email.lower():
                return u
        return None

    def update_last_login(self, user_id: uuid.UUID) -> None:
        if user_id in self.users:
            self.users[user_id]["last_login_at"] = datetime.now(UTC)

    def add_refresh_token(
        self, token_id: uuid.UUID, user_id: uuid.UUID, token_hash: str, expires_at: datetime
    ) -> dict:
        token = {
            "id": token_id,
            "user_id": user_id,
            "token_hash": token_hash,
            "expires_at": expires_at,
            "revoked": False,
        }
        self.refresh_tokens[token_hash] = token
        return token

    def get_refresh_token(self, token_hash: str) -> dict | None:
        token = self.refresh_tokens.get(token_hash)
        if token and not token["revoked"]:
            return token
        return None

    def revoke_user_tokens(self, user_id: uuid.UUID) -> None:
        for t in self.refresh_tokens.values():
            if t["user_id"] == user_id:
                t["revoked"] = True

    def add_password_reset_token(
        self, token_id: uuid.UUID, user_id: uuid.UUID, token_hash: str, expires_at: datetime
    ) -> dict:
        token = {
            "id": token_id,
            "user_id": user_id,
            "token_hash": token_hash,
            "expires_at": expires_at,
            "used": False,
        }
        self.reset_tokens[token_hash] = token
        return token

    def get_password_reset_token(self, token_hash: str) -> dict | None:
        token = self.reset_tokens.get(token_hash)
        if token and not token["used"]:
            return token
        return None

    def mark_reset_token_used(self, token_id: uuid.UUID) -> None:
        for t in self.reset_tokens.values():
            if t["id"] == token_id:
                t["used"] = True

    def update_password(self, user_id: uuid.UUID, hashed_password: str) -> None:
        if user_id in self.users:
            self.users[user_id]["hashed_password"] = hashed_password


# ==============================================================================
# Mock Email Sender
# ==============================================================================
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
# 2. AuthService: Registration, Login & Hashed Password DB Comparison
# ==============================================================================
def test_auth_service_register_and_login():
    store = InMemoryUserStore()
    auth_service = AuthService(store)
    org_id = str(uuid.uuid4())

    # 1. Register user
    user = auth_service.register(
        UserCreate(
            email="testuser@example.com",
            password="StrongPassword2026!",
            organization_id=org_id,
            role="staff",
        )
    )

    assert user.email == "testuser@example.com"
    assert user.role == "staff"

    # Verify password was saved as hash in DB (not plain text)
    db_user = store.get_by_email("testuser@example.com")
    assert db_user is not None
    assert db_user["hashed_password"] != "StrongPassword2026!"
    assert verify_password("StrongPassword2026!", db_user["hashed_password"]) is True

    # 2. Cannot register with duplicate email
    with pytest.raises(ConflictError, match="Email already registered"):
        auth_service.register(
            UserCreate(
                email="testuser@example.com",
                password="AnotherPassword123!",
                organization_id=org_id,
            )
        )

    # 3. Login with correct password -> Success and JWT issued
    tokens = auth_service.login(
        UserLogin(email="testuser@example.com", password="StrongPassword2026!")
    )
    assert tokens.access_token is not None
    assert tokens.refresh_token is not None
    assert tokens.token_type == "bearer"

    # Decode and verify JWT claims
    claims = decode_token(tokens.access_token)
    assert claims["sub"] == user.id
    assert claims["role"] == "staff"
    assert claims["org"] == org_id
    assert claims["type"] == "access"

    # Verify last_login_at was updated
    stored = store.get_by_email("testuser@example.com")
    assert stored is not None
    assert stored["last_login_at"] is not None

    # 4. Login with incorrect password -> Throws ValidationError
    with pytest.raises(ValidationError, match="Invalid email or password"):
        auth_service.login(
            UserLogin(email="testuser@example.com", password="IncorrectPassword!")
        )

    # 5. Login with non-existent email -> Throws ValidationError
    with pytest.raises(ValidationError, match="Invalid email or password"):
        auth_service.login(
            UserLogin(email="unknown@example.com", password="StrongPassword2026!")
        )


def test_auth_service_refresh_token():
    store = InMemoryUserStore()
    auth_service = AuthService(store)
    org_id = str(uuid.uuid4())

    auth_service.register(
        UserCreate(
            email="refresh@example.com",
            password="StrongPassword2026!",
            organization_id=org_id,
        )
    )

    tokens = auth_service.login(
        UserLogin(email="refresh@example.com", password="StrongPassword2026!")
    )

    # Refresh tokens
    new_tokens = auth_service.refresh(TokenRefresh(refresh_token=tokens.refresh_token))
    assert new_tokens.access_token is not None
    assert new_tokens.refresh_token != tokens.refresh_token

    # Old refresh token is revoked
    with pytest.raises(ValidationError, match="Invalid or expired refresh token"):
        auth_service.refresh(TokenRefresh(refresh_token=tokens.refresh_token))


def test_auth_service_password_reset_flow():
    store = InMemoryUserStore()
    auth_service = AuthService(store)
    org_id = str(uuid.uuid4())

    auth_service.register(
        UserCreate(
            email="reset@example.com",
            password="OldPassword123!",
            organization_id=org_id,
        )
    )

    # Request reset
    token = auth_service.request_password_reset(PasswordResetRequest(email="reset@example.com"))
    assert token is not None

    # Reset with new password
    auth_service.reset_password(
        PasswordReset(token=token, new_password="BrandNewPassword456!")
    )

    # Old password no longer works
    with pytest.raises(ValidationError, match="Invalid email or password"):
        auth_service.login(
            UserLogin(email="reset@example.com", password="OldPassword123!")
        )

    # New password works
    login_result = auth_service.login(
        UserLogin(email="reset@example.com", password="BrandNewPassword456!")
    )
    assert login_result.access_token is not None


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
    )

    notif_svc.handle(event)

    # Verification: DB record was added AND email was sent
    assert mock_notif_store.add.called is True
    assert len(sender.sent_messages) == 1
    sent = sender.sent_messages[0]
    assert sent.to_email == "jane.doe@example.com"
    assert "Jane Doe" in sent.html_body


# ==============================================================================
# 5. Full API End-to-End Integration (via TestClient)
# ==============================================================================
def test_api_auth_endpoints():
    # Inject in-memory store into app.state for isolated test
    store = InMemoryUserStore()
    app.state.services["auth"] = AuthService(store)
    mock_sender = MockEmailSender()
    app.state.services["email"] = EmailService(mock_sender)

    client = TestClient(app)
    org_id = str(uuid.uuid4())

    # 1. Register
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "api_user@example.com",
            "password": "Password12345!",
            "organization_id": org_id,
            "role": "staff",
        },
    )
    assert reg_resp.status_code == 201
    data = reg_resp.json()
    assert data["email"] == "api_user@example.com"
    assert "hashed_password" not in data  # Never expose password hash in response
    user_id = data["id"]

    # Welcome email was sent
    assert len(mock_sender.sent_messages) == 1
    assert mock_sender.sent_messages[0].to_email == "api_user@example.com"

    # 2. Login
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "api_user@example.com", "password": "Password12345!"},
    )
    assert login_resp.status_code == 200
    token_data = login_resp.json()
    access_token = token_data["access_token"]
    refresh_token = token_data["refresh_token"]
    assert access_token is not None

    # 3. Call protected /me endpoint with Bearer token
    me_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me_resp.status_code == 200
    me_data = me_resp.json()
    assert me_data["id"] == user_id
    assert me_data["email"] == "api_user@example.com"

    # 4. Call /me without token -> 401 Unauthorized
    unauth_resp = client.get("/api/v1/auth/me")
    assert unauth_resp.status_code == 401

    # 5. Refresh token
    refresh_resp = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refresh_resp.status_code == 200
    assert "access_token" in refresh_resp.json()
