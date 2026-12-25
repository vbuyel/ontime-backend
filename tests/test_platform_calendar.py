from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.adapters.dev_google import DevGoogleConnector, DevPersonalCalendar
from app.api.deps import current_user, get_user_calendar, get_user_google, vault
from app.config import settings
from app.domain.entities import (
    Location,
    Organization,
    Record,
    Service,
    Staff,
    User,
    UserGoogleCredential,
    manager_locations,
    staff_locations,
)
from app.domain.ports import CalendarEvent
from app.main import app

PATH = "/api/calendar"
START = datetime(2030, 4, 3, 6, tzinfo=UTC)
HOUR = timedelta(hours=1)


def times(start: datetime, end: datetime) -> dict[str, str]:
    return {"starts_at": start.isoformat(), "ends_at": end.isoformat()}


def setup(client: TestClient, session: Session, org: Organization) -> tuple[Staff, Service, Location, Location]:
    app.dependency_overrides[current_user] = lambda: org.owner
    branch = Location(organization_id=org.id, name="Немига")
    other = Location(organization_id=org.id, name="Восток")
    service = Service(organization_id=org.id, title="Стрижка", duration_min=60, price=45)
    staff = Staff(organization_id=org.id, name="Мастер", services=[service])
    session.add_all((branch, other, staff))
    session.flush()
    session.execute(
        insert(staff_locations),
        [{"staff_id": staff.id, "location_id": location.id} for location in (branch, other)],
    )
    response = client.post(
        f"{PATH}/shifts",
        json={"staff_id": staff.id, "location_id": branch.id, **times(START, START + 8 * HOUR)},
    )
    assert response.status_code == 201, response.text
    return staff, service, branch, other


def booking(staff: Staff, service: Service, branch: Location, at: datetime = START) -> dict:
    return {
        "staff_id": staff.id,
        "service_id": service.id,
        "location_id": branch.id,
        "starts_at": at.isoformat(),
        "client_name": "Анна",
        "client_phone": "+375291112233",
    }


def test_calendar_without_google(client: TestClient, session: Session, org: Organization) -> None:
    staff, service, branch, _ = setup(client, session, org)
    data = {"staff_id": staff.id, "location_id": branch.id, "kind": "block", **times(START + HOUR, START + 2 * HOUR)}
    block = client.post(f"{PATH}/shifts", json=data).json()
    query = {"location_id": branch.id, "day": str(START.date()), "service_id": service.id}
    starts = [datetime.fromisoformat(slot["starts_at"]) for slot in client.get(f"{PATH}/slots", params=query).json()]
    assert starts[:2] == [START, START + 2 * HOUR]
    assert client.post(f"{PATH}/bookings", json=booking(staff, service, branch, START + HOUR)).status_code == 409
    response = client.post(f"{PATH}/bookings", json=booking(staff, service, branch))
    assert response.status_code == 201, response.text
    record_id = response.json()["entity_id"]
    assert client.post(f"{PATH}/bookings", json=booking(staff, service, branch)).status_code == 409
    assert (
        client.patch(
            f"{PATH}/bookings/{record_id}/move", json={"starts_at": (START + 3 * HOUR).isoformat()}
        ).status_code
        == 200
    )
    assert client.patch(f"{PATH}/shifts/{block['entity_id']}", json={"title": "Обед"}).json()["title"] == "Обед"
    body = times(START, START + 8 * HOUR) | {"types": ["booking"]}
    response = client.get(PATH, params=body)
    assert response.status_code == 200, response.text
    assert [event["type"] for event in response.json()["events"]] == ["booking"]
    assert response.json()["summary"] == {
        "bookings_count": 1,
        "conflicts_count": 0,
        "free_slots_count": 24,
        "load_pct": 12,
    }
    assert client.delete(f"{PATH}/shifts/{block['entity_id']}").status_code == 204


def test_public_slots_offer_one_staff_member_and_cabinet_slots_keep_both(
    client: TestClient, session: Session, org: Organization
) -> None:
    staff, service, branch, _ = setup(client, session, org)
    colleague = Staff(organization_id=org.id, name="Второй мастер", services=[service])
    session.add(colleague)
    session.flush()
    session.execute(insert(staff_locations).values(staff_id=colleague.id, location_id=branch.id))
    data = {"staff_id": colleague.id, "location_id": branch.id, **times(START, START + HOUR)}
    assert client.post(f"{PATH}/shifts", json=data).status_code == 201

    query = {"day": str(START.date()), "service_id": service.id}
    public = client.get(f"/api/public/{org.slug}/slots", params=query)
    cabinet = client.get(f"{PATH}/slots", params=query | {"location_id": branch.id})
    for response, expected in ((public, [staff.id]), (cabinet, [staff.id, colleague.id])):
        assert response.status_code == 200, response.text
        assert [
            slot["staff_id"] for slot in response.json() if datetime.fromisoformat(slot["starts_at"]) == START
        ] == expected


def test_location_and_author_access(client: TestClient, session: Session, org: Organization) -> None:
    staff, service, branch, other = setup(client, session, org)
    manager = User(
        email="manager@example.by",
        password_hash="x",
        first_name="Анна",
        last_name="Иванова",
        role="manager",
        member_organization_id=org.id,
    )
    master = User(
        email="master@example.by",
        password_hash="x",
        first_name="Ольга",
        last_name="Соколова",
        role="master",
        member_organization_id=org.id,
    )
    session.add_all((manager, master))
    session.flush()
    staff.user_id = master.id
    session.execute(insert(manager_locations), [{"manager_id": manager.id, "location_id": branch.id}])
    private = client.post(
        f"{PATH}/events", json={"title": "Совещание", "location_id": branch.id, **times(START, START + HOUR)}
    ).json()
    record = client.post(f"{PATH}/bookings", json=booking(staff, service, branch)).json()
    app.dependency_overrides[current_user] = lambda: manager
    assert client.get(PATH, params=times(START, START + HOUR) | {"location_id": other.id}).status_code == 403
    target = {"starts_at": (START + 2 * HOUR).isoformat(), "location_id": other.id}
    assert client.patch(f"{PATH}/bookings/{record['entity_id']}/move", json=target).status_code == 403
    assert client.patch(f"{PATH}/events/{private['entity_id']}", json={"title": "Другой текст"}).status_code == 403
    app.dependency_overrides[current_user] = lambda: master
    result = client.get(PATH, params=times(START, START + HOUR)).json()
    assert {event["type"] for event in result["events"]} == {"booking", "shift"}
    assert all(not event["can_edit"] for event in result["events"])
    assert client.post(f"{PATH}/bookings", json=booking(staff, service, branch)).status_code == 403
    assert client.get(f"{PATH}/google/status").status_code == 403


def test_personal_import_export_webhook_and_conflict(
    client: TestClient, session: Session, org: Organization, monkeypatch
) -> None:
    staff, service, branch, _ = setup(client, session, org)
    external = DevPersonalCalendar()
    monkeypatch.setattr(settings, "google_webhook_secret", "test-calendar-webhook")
    app.dependency_overrides[get_user_calendar] = lambda: external
    app.dependency_overrides[get_user_google] = lambda: DevGoogleConnector(f"http://testserver{PATH}/google/callback")
    created = client.post(f"{PATH}/bookings", json=booking(staff, service, branch)).json()
    response = client.get(f"{PATH}/google/connect", follow_redirects=False)
    redirect = urlsplit(response.headers["location"])
    response = client.get(f"{redirect.path}?{redirect.query}", follow_redirects=False)
    assert response.headers["location"] == "/app/calendar", response.headers["location"]
    connection = session.get_one(UserGoogleCredential, org.owner_id, populate_existing=True)
    token = vault.open(connection.secret)["refresh_token"]
    events = external.events[f"{token}:primary"]
    assert [event.title for event in events.values()] == ["Запись On Time"]
    external.put(token, "primary", "personal", CalendarEvent("Личные детали", START, START + 2 * HOUR))
    headers = {
        "X-Goog-Channel-ID": connection.watch_channel_id,
        "X-Goog-Channel-Token": settings.google_webhook_secret,
        "X-Goog-Resource-ID": connection.watch_resource_id,
        "X-Goog-Resource-State": "exists",
    }
    assert client.post("/api/webhooks/google", headers=headers).status_code == 200
    query = times(START, START + 8 * HOUR)
    result = client.get(PATH, params=query).json()
    assert result["summary"]["conflicts_count"] == 1
    assert all(event["title"] != "Личные детали" for event in result["events"])
    assert client.post(f"{PATH}/bookings", json=booking(staff, service, branch, START + HOUR)).status_code == 409
    url = f"{PATH}/conflicts/{created['id']}/resolve"
    assert client.post(url, json={"action": "keep_platform"}).status_code == 200
    assert client.post(f"{PATH}/google/sync").status_code == 200
    assert client.get(PATH, params=query).json()["summary"]["conflicts_count"] == 0
    external.put(token, "primary", "personal", CalendarEvent("Личное", START, START + 3 * HOUR))
    assert client.post(f"{PATH}/google/sync").status_code == 200
    assert (
        client.post(url, json={"action": "move_booking", "starts_at": (START + 4 * HOUR).isoformat()}).status_code
        == 200
    )
    assert client.delete(f"{PATH}/google").status_code == 204
    assert client.get(f"{PATH}/google/status").json()["connected"] is False
    assert session.scalar(select(Record.id)) == created["entity_id"]


def test_personal_calendar_restores_missing_future_events_only_on_full_sync(
    client: TestClient, session: Session, org: Organization, monkeypatch
) -> None:
    staff, service, branch, _ = setup(client, session, org)
    external = DevPersonalCalendar()
    app.dependency_overrides[get_user_calendar] = lambda: external
    app.dependency_overrides[get_user_google] = lambda: DevGoogleConnector(f"http://testserver{PATH}/google/callback")
    created = client.post(f"{PATH}/bookings", json=booking(staff, service, branch))
    assert created.status_code == 201
    redirect = urlsplit(client.get(f"{PATH}/google/connect", follow_redirects=False).headers["location"])
    client.get(f"{redirect.path}?{redirect.query}", follow_redirects=False)
    connection = session.get_one(UserGoogleCredential, org.owner_id, populate_existing=True)
    token = vault.open(connection.secret)["refresh_token"]
    events = external.events[f"{token}:primary"]
    old_id, original = events.popitem()

    monkeypatch.setattr(external, "personal_changes", lambda *_: ({}, "partial", False))
    assert client.post(f"{PATH}/google/sync").is_success
    assert not events

    monkeypatch.setattr(external, "personal_changes", lambda *_: ({}, "full", True))
    assert client.post(f"{PATH}/google/sync").is_success
    assert old_id not in events and list(events.values()) == [original]
    new_id = next(iter(events))
    monkeypatch.setattr(external, "personal_changes", lambda *_: ({new_id: None}, "deleted", False))
    assert client.post(f"{PATH}/google/sync").is_success
    assert new_id not in events and list(events.values()) == [original]
