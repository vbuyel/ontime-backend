from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.entities import CallbackRequest, Client, Organization, User
from tests.fakes import SIGNUP, FakeNotifier

CLIENT_SIGNUP = {
    "email": "client@example.by",
    "password": "client-password-1",
    "first_name": "Иван",
    "last_name": "Петров",
    "phone": "+375291234567",
}


def test_client_signup_and_get_account(client: TestClient) -> None:
    response = client.post("/api/auth/client/signup", json=CLIENT_SIGNUP)
    assert response.status_code == 201
    data = response.json()
    assert data["email"] == CLIENT_SIGNUP["email"]
    assert data["first_name"] == "Иван"
    assert data["last_name"] == "Петров"
    assert data["phone"] == "+375291234567"
    assert "id" in data and "created_at" in data

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == {
        "id": data["id"],
        "email": CLIENT_SIGNUP["email"],
        "first_name": "Иван",
        "last_name": "Петров",
        "phone": "+375291234567",
        "role": "director",
        "location_ids": [],
        "organization": None,
    }

    account = client.get("/api/client/account")
    assert account.status_code == 200
    assert account.json() == data


def test_client_signup_duplicate_email_rejected_and_same_phone_allowed(client: TestClient) -> None:
    assert client.post("/api/auth/client/signup", json=CLIENT_SIGNUP).status_code == 201

    duplicate = client.post("/api/auth/client/signup", json=CLIENT_SIGNUP | {"email": "CLIENT@example.by"})
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Пользователь с таким email уже зарегистрирован"}

    same_phone = client.post("/api/auth/client/signup", json=CLIENT_SIGNUP | {"email": "other@example.by"})
    assert same_phone.status_code == 201


@pytest.mark.parametrize(
    "overrides",
    [
        {"phone": "80291234567"},
        {"phone": "+79991234567"},
        {"password": "short"},
        {"first_name": "   "},
        {"last_name": ""},
        {"email": "not-an-email"},
    ],
)
def test_client_signup_validation(client: TestClient, overrides: dict[str, str]) -> None:
    response = client.post("/api/auth/client/signup", json=CLIENT_SIGNUP | overrides)
    assert response.status_code == 422


def test_client_login_logout_and_role_isolation(client: TestClient) -> None:
    assert client.get("/api/client/account").status_code == 401

    assert client.post("/api/auth/client/signup", json=CLIENT_SIGNUP).status_code == 201
    assert client.get("/api/org").status_code == 403

    client.post("/api/auth/logout")
    assert client.get("/api/client/account").status_code == 401

    wrong = client.post("/api/auth/client/login", json={"email": CLIENT_SIGNUP["email"], "password": "wrong-password"})
    assert wrong.status_code == 401
    assert wrong.json() == {"detail": "Неверный email или пароль"}

    ok = client.post(
        "/api/auth/client/login", json={"email": CLIENT_SIGNUP["email"], "password": CLIENT_SIGNUP["password"]}
    )
    assert ok.status_code == 204
    assert client.get("/api/client/account").status_code == 200

    # Owner cannot use client-only login or client account endpoints
    client.post("/api/auth/logout")
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    assert client.get("/api/client/account").status_code == 403
    assert client.patch("/api/client/account", json={"first_name": "X"}).status_code == 403
    assert client.delete("/api/client/account").status_code == 403

    owner_as_client = client.post(
        "/api/auth/client/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]}
    )
    assert owner_as_client.status_code == 401


def test_client_account_update(client: TestClient, email: FakeNotifier) -> None:
    assert client.post("/api/auth/client/signup", json=CLIENT_SIGNUP).status_code == 201

    patched = client.patch("/api/client/account", json={"first_name": "  Пётр  ", "phone": "+375447654321"})
    assert patched.status_code == 200
    assert patched.json()["first_name"] == "Пётр"
    assert patched.json()["last_name"] == "Петров"
    assert patched.json()["phone"] == "+375447654321"

    noop = client.patch("/api/client/account", json={})
    assert noop.status_code == 200
    assert noop.json()["first_name"] == "Пётр"

    assert client.patch("/api/client/account", json={"phone": None}).status_code == 422
    assert client.patch("/api/client/account", json={"first_name": None}).status_code == 422
    assert client.patch("/api/client/account", json={"phone": "12345"}).status_code == 422

    # Email/password change works via existing confirmation flow
    change = client.post(
        "/api/auth/change-request",
        json={"current_password": CLIENT_SIGNUP["password"], "email": "newclient@example.by"},
    )
    assert change.status_code == 204
    token = email.sent[-1][1].text.split("token=")[1].split()[0]
    assert client.post("/api/auth/change", json={"token": token}).status_code == 204
    assert client.get("/api/client/account").json()["email"] == "newclient@example.by"


def test_client_account_delete_anonymizes_user_and_linked_profiles(
    client: TestClient, session: Session, org: Organization
) -> None:
    created = client.post("/api/auth/client/signup", json=CLIENT_SIGNUP)
    assert created.status_code == 201
    user_id = created.json()["id"]
    saved_cookie = client.cookies.get("ot_session")
    assert saved_cookie is not None

    profile = Client(
        organization_id=org.id,
        user_id=user_id,
        phone=CLIENT_SIGNUP["phone"],
        name="Иван Петров",
        email=CLIENT_SIGNUP["email"],
        telegram_chat_id=123456,
        marketing_consent_at=datetime.now(UTC),
    )
    own_callback = CallbackRequest(
        organization_id=org.id, phone=CLIENT_SIGNUP["phone"], name="Иван", note="Перезвоните"
    )
    other_callback = CallbackRequest(organization_id=org.id, phone="+375299999999", name="Другой", note="Вопрос")
    session.add_all([profile, own_callback, other_callback])
    session.flush()

    deleted = client.delete("/api/client/account")
    assert deleted.status_code == 204

    # Session is cleared and replaying the old JWT is rejected
    assert client.get("/api/client/account").status_code == 401
    client.cookies.set("ot_session", saved_cookie)
    assert client.get("/api/client/account").status_code == 401
    assert client.get("/api/auth/me").status_code == 401

    # Login with old credentials fails
    assert (
        client.post(
            "/api/auth/client/login", json={"email": CLIENT_SIGNUP["email"], "password": CLIENT_SIGNUP["password"]}
        ).status_code
        == 401
    )

    # User and linked CRM profile are anonymized in DB
    session.expire_all()
    user = session.get(User, user_id)
    assert user is not None
    assert user.email == f"deleted-{user_id}@invalid"
    assert (user.first_name, user.last_name, user.phone, user.password_hash) == ("", "", None, "!")
    assert user.deleted_at is not None

    refreshed_profile = session.get(Client, profile.id)
    assert refreshed_profile is not None
    assert refreshed_profile.name == "Удалённый клиент"
    assert refreshed_profile.phone is None
    assert refreshed_profile.email is None
    assert refreshed_profile.telegram_chat_id is None
    assert refreshed_profile.unsubscribed_at is not None
    assert refreshed_profile.deleted_at is not None

    remaining_callbacks = list(session.scalars(select(CallbackRequest).filter_by(organization_id=org.id)))
    assert [cb.phone for cb in remaining_callbacks] == ["+375299999999"]

    # Freed email can be registered again
    recreated = client.post("/api/auth/client/signup", json=CLIENT_SIGNUP)
    assert recreated.status_code == 201
    assert recreated.json()["id"] != user_id


def test_db_constraints_for_user_phone_and_client_phone(session: Session, org: Organization) -> None:
    session.add(User(email="badphone@example.by", password_hash="x", first_name="A", last_name="B", phone="12345"))
    with pytest.raises(IntegrityError) as user_err:
        session.flush()
    assert isinstance(user_err.value.orig, CheckViolation)
    session.rollback()

    session.add(Client(organization_id=org.id, phone=None, name="Без телефона"))
    with pytest.raises(IntegrityError) as client_err:
        session.flush()
    assert isinstance(client_err.value.orig, CheckViolation)
    session.rollback()
