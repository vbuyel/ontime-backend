from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.entities import Organization, Staff
from app.main import app
from tests.fakes import SIGNUP


def signup(client: TestClient, **overrides: str) -> dict:
    response = client.post("/api/auth/signup", json=SIGNUP | overrides)
    assert response.status_code == 204, response.text
    me = client.get("/api/auth/me").json()
    assert me["role"] == "director"
    assert len(me["location_ids"]) == 1
    return me


def add_location(client: TestClient, name: str) -> int:
    response = client.post("/api/locations", json={"name": name, "timezone": "Europe/Minsk"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_director_manages_only_own_locations(client: TestClient) -> None:
    first_location = signup(client)["location_ids"][0]
    second_client = TestClient(app)
    other_location = signup(second_client, unp="190000002", email="other@example.by")["location_ids"][0]
    new_location = add_location(client, "Восток")
    assert [item["id"] for item in client.get("/api/locations").json()] == [first_location, new_location]

    assert client.patch(f"/api/locations/{other_location}", json={"name": "Новое имя"}).status_code == 404
    assert client.delete(f"/api/locations/{other_location}").status_code == 404
    assert client.patch(f"/api/locations/{new_location}", json={"timezone": "bad-zone"}).status_code == 422
    assert client.patch(f"/api/locations/{new_location}", json={"name": "Новая точка"}).json()["name"] == "Новая точка"
    assert client.delete(f"/api/locations/{new_location}").status_code == 204
    assert client.get("/api/auth/me").json()["location_ids"] == [first_location]


def test_manager_scope_and_deactivation(client: TestClient, session: Session) -> None:
    me = signup(client)
    first_location = me["location_ids"][0]
    second_location = add_location(client, "Восток")
    org_id = session.scalar(select(Organization.id).where(Organization.owner_id == me["id"]))
    assert org_id is not None
    staff = Staff(organization_id=org_id, name="Ольга")
    session.add(staff)
    session.flush()
    assert client.put(
        f"/api/staff/{staff.id}/locations", json={"location_ids": [first_location, second_location]}
    ).is_success

    body = {
        "email": "manager@example.by",
        "password": "valid-password",
        "first_name": "Анна",
        "last_name": "Иванова",
        "location_ids": [first_location],
    }
    created = client.post("/api/managers", json=body)
    assert created.status_code == 201, created.text
    manager_id = created.json()["id"]
    assert client.post("/api/managers", json=body).status_code == 409
    assert client.get("/api/managers").json()[0]["id"] == manager_id

    manager = TestClient(app)
    login = {"email": body["email"], "password": body["password"]}
    assert manager.post("/api/auth/login", json=login).status_code == 204
    assert manager.get("/api/auth/me").json()["location_ids"] == [first_location]
    assert manager.get("/api/auth/me").json()["role"] == "manager"
    assert [item["id"] for item in manager.get("/api/locations").json()] == [first_location]
    assert manager.get("/api/managers").status_code == 403
    assert manager.get("/api/credentials").status_code == 403
    assert manager.put(f"/api/staff/{staff.id}/locations", json={"location_ids": [second_location]}).status_code == 403
    assert manager.put(f"/api/staff/{staff.id}/locations", json={"location_ids": []}).status_code == 200
    first_assignment = client.put(f"/api/managers/{manager_id}/locations", json={"location_ids": [second_location]})
    assert first_assignment.json()["location_ids"] == [second_location]
    assert manager.put(f"/api/staff/{staff.id}/locations", json={"location_ids": [second_location]}).status_code == 200
    assert client.delete(f"/api/managers/{manager_id}").status_code == 204
    assert manager.get("/api/auth/me").status_code == 401
    assert manager.post("/api/auth/login", json=login).status_code == 401
    assert client.patch(f"/api/managers/{manager_id}", json={"is_active": True}).status_code == 200
    assert manager.get("/api/auth/me").status_code == 401
    assert manager.post("/api/auth/login", json=login).status_code == 204
