import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.entities import Organization, User
from app.domain.errors import RegistryUnavailable, UnpNotFound
from app.domain.services.organizations import OrganizationService
from app.domain.services.workflows import WorkflowService
from tests.fakes import SIGNUP, FakeNotifier, FakeRegistry


def signup(session: Session, registry: FakeRegistry, **overrides: str) -> User:
    return OrganizationService(session, registry, WorkflowService(session)).signup(**SIGNUP | overrides)


def test_signup_with_found_unp_is_verified(session: Session) -> None:
    org = signup(session, FakeRegistry()).organization
    assert (org.unp_verified, org.slug) == (True, "salon-sharm")


def test_signup_with_unknown_unp_is_rejected(session: Session) -> None:
    with pytest.raises(UnpNotFound, match="УНП не найден в реестре"):
        signup(session, FakeRegistry(None))


def test_signup_with_registry_down_is_accepted_unverified(session: Session) -> None:
    assert signup(session, FakeRegistry(RegistryUnavailable())).organization.unp_verified is False


def test_slug_gets_a_unique_suffix(session: Session) -> None:
    signup(session, FakeRegistry())
    second = signup(session, FakeRegistry(), unp="190000002", email="b@example.by")
    assert second.organization.slug == "salon-sharm-2"


def test_retry_unverified_marks_found_orgs(session: Session) -> None:
    org = signup(session, FakeRegistry(RegistryUnavailable())).organization
    OrganizationService(session, FakeRegistry(RegistryUnavailable()), WorkflowService(session)).retry_unverified()
    assert org.unp_verified is False
    OrganizationService(session, FakeRegistry(), WorkflowService(session)).retry_unverified()
    assert session.get(Organization, org.id).unp_verified is True


def test_signup_login_logout(client: TestClient) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    assert client.get("/api/auth/me").json()["organization"]["slug"] == "salon-sharm"

    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").json() == {"detail": "Требуется вход"}

    wrong = client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": "не тот"})
    assert wrong.json() == {"detail": "Неверный email или пароль"}
    assert client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]}).is_success
    assert client.get("/api/org").json()["unp_verified"] is True


def test_password_reset(client: TestClient, email: FakeNotifier) -> None:
    client.post("/api/auth/signup", json=SIGNUP)
    client.post("/api/auth/reset-request", json={"email": SIGNUP["email"]})
    token = email.sent[0][1].text.split("token=")[1].split()[0]

    assert client.post("/api/auth/reset", json={"token": token + "x", "password": "новый-пароль"}).status_code == 400
    assert client.post("/api/auth/reset", json={"token": token, "password": "новый-пароль"}).is_success
    assert client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": "новый-пароль"}).is_success


def change_link(client: TestClient, mailbox: FakeNotifier, **body: str) -> str:
    assert client.post("/api/auth/change-request", json=body).status_code == 204
    return mailbox.sent[-1][1].text.split("token=")[1].split()[0]


def test_change_email_and_password_after_confirming_from_current_email(client: TestClient, email: FakeNotifier) -> None:
    client.post("/api/auth/signup", json=SIGNUP)
    wrong = client.post("/api/auth/change-request", json={"current_password": "не тот", "password": "новый-пароль"})
    assert wrong.json() == {"detail": "Неверный текущий пароль"}

    token = change_link(
        client, email, current_password=SIGNUP["password"], email="new@example.by", password="новый-пароль"
    )
    assert email.sent[-1][0].email == SIGNUP["email"]
    assert client.get("/api/auth/me").json()["email"] == SIGNUP["email"]  # nothing changes before confirmation

    assert client.post("/api/auth/change", json={"token": token[:-2]}).status_code == 400
    assert client.post("/api/auth/change", json={"token": token}).is_success
    assert client.post("/api/auth/change", json={"token": token}).status_code == 400  # single use
    assert client.post("/api/auth/login", json={"email": "new@example.by", "password": "новый-пароль"}).is_success


def test_change_to_a_taken_email_is_rejected(client: TestClient, email: FakeNotifier) -> None:
    client.post("/api/auth/signup", json=SIGNUP | {"unp": "190000002", "email": "taken@example.by"})
    client.post("/api/auth/signup", json=SIGNUP)
    taken = client.post(
        "/api/auth/change-request", json={"current_password": SIGNUP["password"], "email": "TAKEN@example.by"}
    )
    assert taken.status_code == 409
    nothing = client.post("/api/auth/change-request", json={"current_password": SIGNUP["password"]})
    assert nothing.json() == {"detail": "Укажите новый email или новый пароль"}
