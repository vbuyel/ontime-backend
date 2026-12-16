from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import SESSION_COOKIE, get_auth
from app.config import settings
from app.domain.entities import Organization, User
from tests.fakes import SIGNUP, FakeNotifier, FakeRegistry
from tests.test_auth import change_link, signup


@pytest.fixture
def second_device(client: TestClient) -> Iterator[TestClient]:
    device = TestClient(client.app)
    yield device
    device.close()


def test_logout_all_revokes_both_devices_and_allows_a_new_login(client: TestClient, second_device: TestClient) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    credentials = {"email": SIGNUP["email"], "password": SIGNUP["password"]}
    assert second_device.post("/api/auth/login", json=credentials).status_code == 204
    saved_token = client.cookies[SESSION_COOKIE]
    assert second_device.get("/api/auth/me").status_code == 200

    response = client.post("/api/auth/logout-all", json={})
    assert response.status_code == 204
    assert response.content == b""
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert SESSION_COOKIE not in client.cookies
    assert client.get("/api/auth/me").status_code == 401
    assert second_device.get("/api/auth/me").status_code == 401
    assert second_device.get("/api/org").status_code == 401

    client.cookies.set(SESSION_COOKIE, saved_token)
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/logout-all", json={}).status_code == 401
    client.cookies.clear()
    assert client.post("/api/auth/login", json=credentials).status_code == 204
    assert client.get("/api/auth/me").status_code == 200
    assert second_device.get("/api/auth/me").status_code == 401


def test_logout_all_does_not_revoke_another_users_sessions(client: TestClient, second_device: TestClient) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    other = SIGNUP | {"email": "other@example.by", "unp": "190000002"}
    assert second_device.post("/api/auth/signup", json=other).status_code == 204

    assert client.post("/api/auth/logout-all", json={}).status_code == 204
    response = second_device.get("/api/auth/me")
    assert response.status_code == 200
    assert response.json()["email"] == other["email"]


@pytest.mark.parametrize("token", [None, "invalid"])
def test_logout_all_requires_a_valid_session(client: TestClient, token: str | None) -> None:
    if token is not None:
        client.cookies.set(SESSION_COOKIE, token)
    response = client.post("/api/auth/logout-all", json={})
    assert response.status_code == 401
    assert response.json() == {"detail": "Требуется вход"}


def test_legacy_token_works_until_sessions_are_revoked(client: TestClient, session: Session) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    user = session.scalar(select(User).filter_by(email=SIGNUP["email"]))
    token = jwt.encode(
        {"sub": str(user.id), "exp": datetime.now(UTC) + timedelta(days=1)},
        settings.jwt_secret,
        algorithm="HS256",
    )
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout-all", json={}).status_code == 204

    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("version", [None, "0", False, 0.0, -1, 1])
def test_invalid_token_version_is_rejected(client: TestClient, org: Organization, version: object) -> None:
    token = jwt.encode(
        {"sub": str(org.owner_id), "exp": datetime.now(UTC) + timedelta(days=1), "token_version": version},
        settings.jwt_secret,
        algorithm="HS256",
    )
    client.cookies.set(SESSION_COOKIE, token)
    response = client.post("/api/auth/logout-all", json={})
    assert response.status_code == 401
    assert response.json() == {"detail": "Требуется вход"}


@pytest.mark.parametrize("missing", ["sub", "exp"])
def test_session_token_requires_subject_and_expiration(client: TestClient, org: Organization, missing: str) -> None:
    payload = {"sub": str(org.owner_id), "exp": datetime.now(UTC) + timedelta(days=1)}
    del payload[missing]
    token = jwt.encode(payload, settings.jwt_secret, algorithm="HS256")
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/api/auth/me").status_code == 401


def test_expired_session_cannot_revoke_other_sessions(client: TestClient, org: Organization) -> None:
    token = jwt.encode(
        {"sub": str(org.owner_id), "exp": datetime.now(UTC) - timedelta(seconds=1), "token_version": 0},
        settings.jwt_secret,
        algorithm="HS256",
    )
    client.cookies.set(SESSION_COOKIE, token)
    assert client.post("/api/auth/logout-all", json={}).status_code == 401
    assert org.owner.token_version == 0


def test_password_reset_revokes_both_devices(
    client: TestClient, second_device: TestClient, email: FakeNotifier
) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    assert (
        second_device.post(
            "/api/auth/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]}
        ).status_code
        == 204
    )
    client.post("/api/auth/reset-request", json={"email": SIGNUP["email"]})
    token = email.sent[-1][1].text.split("token=")[1].split()[0]

    assert client.post("/api/auth/reset", json={"token": token[:-20], "password": "новый-пароль"}).status_code == 400
    assert client.get("/api/auth/me").status_code == 200
    assert second_device.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/reset", json={"token": token, "password": "новый-пароль"}).status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    assert second_device.get("/api/auth/me").status_code == 401
    assert (
        client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": "новый-пароль"}).status_code == 204
    )
    assert client.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("new_email", [None, "new@example.by"])
def test_confirmed_password_change_revokes_both_devices(
    client: TestClient, second_device: TestClient, email: FakeNotifier, new_email: str | None
) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    assert (
        second_device.post(
            "/api/auth/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]}
        ).status_code
        == 204
    )
    changes = {"password": "новый-пароль"}
    if new_email:
        changes["email"] = new_email
    token = change_link(client, email, current_password=SIGNUP["password"], **changes)
    assert client.get("/api/auth/me").status_code == 200
    assert second_device.get("/api/auth/me").status_code == 200

    assert client.post("/api/auth/change", json={"token": token[:-20]}).status_code == 400
    assert client.get("/api/auth/me").status_code == 200
    assert second_device.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/change", json={"token": token}).status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    assert second_device.get("/api/auth/me").status_code == 401
    assert (
        client.post(
            "/api/auth/login", json={"email": new_email or SIGNUP["email"], "password": changes["password"]}
        ).status_code
        == 204
    )


def test_email_only_change_keeps_sessions(client: TestClient, second_device: TestClient, email: FakeNotifier) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    assert (
        second_device.post(
            "/api/auth/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]}
        ).status_code
        == 204
    )
    token = change_link(client, email, current_password=SIGNUP["password"], email="new@example.by")

    assert client.post("/api/auth/change", json={"token": token}).status_code == 204
    for device in (client, second_device):
        response = device.get("/api/auth/me")
        assert response.status_code == 200
        assert response.json()["email"] == "new@example.by"


def test_failed_password_change_does_not_revoke_sessions(
    client: TestClient, second_device: TestClient, session: Session, email: FakeNotifier
) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    assert (
        second_device.post(
            "/api/auth/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]}
        ).status_code
        == 204
    )
    other = signup(session, FakeRegistry(), email="taken@example.by", unp="190000002")
    token = change_link(
        client, email, current_password=SIGNUP["password"], email="new@example.by", password="новый-пароль"
    )
    other.email = "new@example.by"
    session.commit()

    assert client.post("/api/auth/change", json={"token": token}).status_code == 409
    assert client.get("/api/auth/me").status_code == 200
    assert second_device.get("/api/auth/me").status_code == 200
    assert (
        client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]}).status_code
        == 204
    )


def test_revocation_uses_the_database_version_even_when_user_is_stale(
    session: Session, org: Organization, email: FakeNotifier
) -> None:
    session.execute(
        update(User).where(User.id == org.owner_id).values(token_version=3).execution_options(synchronize_session=False)
    )
    assert org.owner.token_version == 0
    get_auth(session, email).logout_all(org.owner)
    assert org.owner.token_version == 4
    session.refresh(org.owner)
    assert org.owner.token_version == 4


def test_database_rejects_negative_token_version(session: Session, org: Organization) -> None:
    with pytest.raises(IntegrityError), session.begin_nested():
        org.owner.token_version = -1
        session.flush()
