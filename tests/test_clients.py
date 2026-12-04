from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.entities import Client, ClientTag, Organization, Record, User
from app.domain.errors import ClientBlocked
from app.domain.services.clients import DELETED_CLIENT_NAME, ClientService
from tests.conftest import Salon

NOW = datetime(2030, 6, 1, 12, tzinfo=UTC)
HOUR = timedelta(hours=1)


def test_list_clients_stats_sorting_and_filters(session: Session, org: Organization, salon: Salon) -> None:
    anna = Client(
        organization_id=org.id,
        phone="+375291111111",
        name="Анна Иванова",
        email="anna@example.by",
        telegram_chat_id=101,
        marketing_consent_at=NOW - timedelta(days=10),
        created_at=NOW - timedelta(days=120),
    )
    boris = Client(
        organization_id=org.id,
        phone="+375292222222",
        name="Борис Петров",
        marketing_consent_at=NOW - timedelta(days=50),
        unsubscribed_at=NOW - timedelta(days=5),
        created_at=NOW - timedelta(days=100),
    )
    claire = Client(
        organization_id=org.id,
        phone="+375293333333",
        name="Светлана",
        created_at=NOW - timedelta(days=1),
    )
    deleted = Client(
        organization_id=org.id,
        phone=None,
        name=DELETED_CLIENT_NAME,
        deleted_at=NOW - timedelta(days=2),
        created_at=NOW - timedelta(days=200),
    )
    other_user = User(email="other@ontime.by", password_hash="x", first_name="О", last_name="К")
    other_org = Organization(owner=other_user, name="Другой", slug="other-salon", unp="190000099")
    session.add_all([anna, boris, claire, deleted, other_org])
    session.flush()
    session.add(Client(organization_id=other_org.id, phone="+375291111111", name="Чужой клиент"))
    session.add_all([ClientTag(client_id=anna.id, tag="vip"), ClientTag(client_id=boris.id, tag="постоянный")])

    # Anna: 2 done visits (recent + old), 1 future confirmed, 1 pending
    session.add_all(
        [
            Record(
                staff=salon.master,
                service=salon.service,
                client=anna,
                starts_at=NOW - timedelta(days=5),
                ends_at=NOW - timedelta(days=5) + HOUR,
                confirmed_at=NOW - timedelta(days=6),
            ),
            Record(
                staff=salon.master,
                service=salon.service,
                client=anna,
                starts_at=NOW - timedelta(days=30),
                ends_at=NOW - timedelta(days=30) + HOUR,
                confirmed_at=NOW - timedelta(days=31),
            ),
            Record(
                staff=salon.master,
                service=salon.service,
                client=anna,
                starts_at=NOW + timedelta(days=2),
                ends_at=NOW + timedelta(days=2) + HOUR,
                confirmed_at=NOW - timedelta(hours=1),
            ),
            Record(
                staff=salon.master,
                service=salon.service,
                client=anna,
                starts_at=NOW + timedelta(days=3),
                ends_at=NOW + timedelta(days=3) + HOUR,
            ),
            # Boris: 1 old done visit (> 90 days ago)
            Record(
                staff=salon.master,
                service=salon.service,
                client=boris,
                starts_at=NOW - timedelta(days=100),
                ends_at=NOW - timedelta(days=100) + HOUR,
                confirmed_at=NOW - timedelta(days=101),
            ),
        ]
    )
    session.flush()

    service = ClientService(session, lambda: NOW)
    all_clients = service.list_clients(org)
    assert [c.name for c in all_clients] == ["Анна Иванова", "Борис Петров", "Светлана"]

    anna_row = all_clients[0]
    assert anna_row.visits_count == 2
    assert anna_row.revenue == Decimal(90)
    assert anna_row.last_visit_at == NOW - timedelta(days=5) + HOUR
    assert anna_row.telegram_connected is True
    assert anna_row.tags == ["vip"]

    assert [c.name for c in service.list_clients(org, q="анна")] == ["Анна Иванова"]
    assert [c.name for c in service.list_clients(org, q="+37529222")] == ["Борис Петров"]
    assert [c.name for c in service.list_clients(org, tag="VIP")] == ["Анна Иванова"]
    assert [c.name for c in service.list_clients(org, has_consent=True)] == ["Анна Иванова"]
    assert [c.name for c in service.list_clients(org, has_consent=False)] == ["Борис Петров", "Светлана"]
    assert [c.name for c in service.list_clients(org, inactive_days=90)] == ["Борис Петров", "Светлана"]


def test_client_card_crud_tags_and_validation(
    owner: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    first = Client(organization_id=org.id, phone="+375291112233", name="Анна", email="anna@example.by")
    second = Client(organization_id=org.id, phone="+375291112244", name="Олег")
    session.add_all([first, second])
    session.flush()

    past = datetime.now(UTC) - timedelta(days=2)
    future = datetime.now(UTC) + timedelta(days=2)
    session.add_all(
        [
            Record(
                staff=salon.master,
                service=salon.service,
                client=first,
                starts_at=past,
                ends_at=past + HOUR,
                confirmed_at=past - HOUR,
            ),
            Record(
                staff=salon.master,
                service=salon.service,
                client=first,
                starts_at=future,
                ends_at=future + HOUR,
                confirmed_at=past,
            ),
            Record(
                staff=salon.master,
                service=salon.service,
                client=first,
                starts_at=future + timedelta(days=1),
                ends_at=future + timedelta(days=1) + HOUR,
            ),
        ]
    )
    session.flush()

    card = owner.get(f"/api/clients/{first.id}")
    assert card.status_code == 200
    body = card.json()
    assert body["visits_count"] == 1
    assert body["revenue"] == "45.00"
    assert [r["status"] for r in body["records"]] == ["pending", "confirmed", "done"]
    assert body["records"][0]["confirm_by"] is not None
    assert body["records"][1]["confirm_by"] is None

    # Pending records also expose client_id for linking to the card
    [pending] = owner.get("/api/records/pending").json()
    assert pending["client_id"] == first.id

    # Partial PATCH updates name/notes and preserves email when omitted
    patched = owner.patch(f"/api/clients/{first.id}", json={"name": "  Анна Смирнова ", "notes": "Любит кофе"})
    assert patched.status_code == 200
    assert patched.json()["name"] == "Анна Смирнова"
    assert patched.json()["notes"] == "Любит кофе"
    assert patched.json()["email"] == "anna@example.by"

    # Explicit null clears email, but is rejected for name/phone/notes
    cleared = owner.patch(f"/api/clients/{first.id}", json={"email": None})
    assert cleared.status_code == 200
    assert cleared.json()["email"] is None
    for invalid in ({"name": None}, {"phone": None}, {"notes": None}, {"phone": "123"}, {"notes": "x" * 2001}):
        assert owner.patch(f"/api/clients/{first.id}", json=invalid).status_code == 422

    # Duplicate phone within the same organization returns 409
    dup = owner.patch(f"/api/clients/{first.id}", json={"phone": second.phone})
    assert dup.status_code == 409
    assert dup.json()["detail"] == "Клиент с таким телефоном уже существует"

    # Tags: lowercase normalization, idempotency, max 10 limit, removal
    assert owner.post(f"/api/clients/{first.id}/tags", json={"tag": " VIP "}).json() == {"tags": ["vip"]}
    assert owner.post(f"/api/clients/{first.id}/tags", json={"tag": "vip"}).json() == {"tags": ["vip"]}
    for idx in range(2, 11):
        assert owner.post(f"/api/clients/{first.id}/tags", json={"tag": f"tag{idx}"}).status_code == 200
    too_many = owner.post(f"/api/clients/{first.id}/tags", json={"tag": "tag11"})
    assert too_many.status_code == 400
    assert too_many.json()["detail"] == "Нельзя добавить больше 10 тегов"
    removed = owner.delete(f"/api/clients/{first.id}/tags/VIP")
    assert removed.status_code == 200
    assert "vip" not in removed.json()["tags"]
    assert len(removed.json()["tags"]) == 9


def test_blocking_forbids_booking_waitlist_and_marketing(
    owner: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(days=2)
    salon.work(start - HOUR, start + 4 * HOUR)

    client = Client(
        organization_id=org.id,
        phone="+375291112233",
        name="Иван",
        marketing_consent_at=datetime.now(UTC),
    )
    session.add(client)
    session.flush()

    blocked = owner.post(f"/api/clients/{client.id}/block")
    assert blocked.status_code == 200
    assert blocked.json()["blocked_at"] is not None

    # Excluded from marketing audience
    assert ClientService(session).audience(org.id) == []

    # Public booking is refused with 403
    booking = owner.post(
        "/api/public/salon/bookings",
        json={
            "service_id": salon.service.id,
            "staff_id": salon.master.id,
            "starts_at": start.isoformat(),
            "name": "Иван",
            "phone": client.phone,
        },
    )
    assert booking.status_code == 403
    assert booking.json()["detail"] == ClientBlocked.message

    # Waitlist join is also refused with 403
    waitlist = owner.post(
        "/api/public/salon/waitlist",
        json={
            "service_id": salon.service.id,
            "date": start.date().isoformat(),
            "time_from": "10:00",
            "time_to": "14:00",
            "name": "Иван",
            "phone": client.phone,
        },
    )
    assert waitlist.status_code == 403
    assert waitlist.json()["detail"] == ClientBlocked.message

    # Unblocking restores booking and marketing audience
    unblocked = owner.post(f"/api/clients/{client.id}/unblock")
    assert unblocked.status_code == 200
    assert unblocked.json()["blocked_at"] is None
    assert [c.id for c in ClientService(session).audience(org.id)] == [client.id]
    booking_ok = owner.post(
        "/api/public/salon/bookings",
        json={
            "service_id": salon.service.id,
            "staff_id": salon.master.id,
            "starts_at": start.isoformat(),
            "name": "Иван",
            "phone": client.phone,
        },
    )
    assert booking_ok.status_code == 201


def test_delete_client_anonymizes_and_preserves_records(
    owner: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    past = datetime.now(UTC) - timedelta(days=1)
    client = Client(
        organization_id=org.id,
        phone="+375291112233",
        name="Мария",
        email="maria@example.by",
        notes="Аллергия",
        telegram_chat_id=555,
        marketing_consent_at=past,
    )
    session.add(client)
    session.flush()
    session.add(ClientTag(client_id=client.id, tag="vip"))
    session.add(
        Record(
            staff=salon.master,
            service=salon.service,
            client=client,
            starts_at=past,
            ends_at=past + HOUR,
            confirmed_at=past - HOUR,
        )
    )
    session.flush()

    assert owner.delete(f"/api/clients/{client.id}").status_code == 204

    # Excluded from list, but card remains readable in anonymized form with records intact
    assert owner.get("/api/clients").json() == []
    card = owner.get(f"/api/clients/{client.id}").json()
    assert card["name"] == DELETED_CLIENT_NAME
    assert card["phone"] is None
    assert card["email"] is None
    assert card["notes"] == ""
    assert card["tags"] == []
    assert card["telegram_connected"] is False
    assert card["deleted_at"] is not None
    assert card["visits_count"] == 1
    assert len(card["records"]) == 1

    # Mutations on a deleted client return 409
    assert owner.patch(f"/api/clients/{client.id}", json={"name": "Новое"}).status_code == 409
    assert owner.post(f"/api/clients/{client.id}/tags", json={"tag": "new"}).status_code == 409
    assert owner.post(f"/api/clients/{client.id}/block").status_code == 409
    assert owner.delete(f"/api/clients/{client.id}").status_code == 409

    # Another client can be deleted in the same org (multiple NULL phones allowed)
    other = Client(organization_id=org.id, phone="+375291112233", name="Новая Мария")
    session.add(other)
    session.flush()
    assert owner.delete(f"/api/clients/{other.id}").status_code == 204


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"phone": None, "deleted_at": None},
        {"phone": "+375291112233", "deleted_at": NOW},
        {"phone": "+375291112233", "notes": "x" * 2001},
    ],
)
def test_database_enforces_client_card_constraints(session: Session, org: Organization, bad_fields: dict) -> None:
    session.add(Client(organization_id=org.id, name="Тест", **bad_fields))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


@pytest.mark.parametrize("bad_tag", ["", "Uppercase", " padded ", "a" * 21])
def test_database_enforces_client_tag_constraints(session: Session, org: Organization, bad_tag: str) -> None:
    client = Client(organization_id=org.id, phone="+375291112233", name="Тест")
    session.add(client)
    session.flush()
    session.add(ClientTag(client_id=client.id, tag=bad_tag))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_pagination_bounds_slash_tags_and_tenant_isolation(
    client: TestClient, owner: TestClient, session: Session, org: Organization
) -> None:
    # Unauthenticated request returns 401
    from app.api.deps import current_org
    from app.main import app

    saved = app.dependency_overrides.pop(current_org)
    try:
        assert client.get("/api/clients").status_code == 401
    finally:
        app.dependency_overrides[current_org] = saved

    first = Client(organization_id=org.id, phone="+375291110001", name="Первый")
    second = Client(organization_id=org.id, phone="+375291110002", name="Второй")
    other_user = User(email="isolated@ontime.by", password_hash="x", first_name="И", last_name="К")
    other_org = Organization(owner=other_user, name="Изолированный", slug="isolated-salon", unp="190000088")
    session.add_all([first, second, other_org])
    session.flush()
    foreign = Client(organization_id=other_org.id, phone="+375291110003", name="Чужой")
    session.add(foreign)
    session.flush()

    # Cross-tenant isolation returns 404
    assert owner.get(f"/api/clients/{foreign.id}").status_code == 404
    assert owner.patch(f"/api/clients/{foreign.id}", json={"name": "Хак"}).status_code == 404
    assert owner.delete(f"/api/clients/{foreign.id}").status_code == 404

    # Pagination & inactive_days upper bound
    assert len(owner.get("/api/clients?limit=1&offset=0").json()) == 1
    assert len(owner.get("/api/clients?limit=1&offset=1").json()) == 1
    assert owner.get("/api/clients?inactive_days=999999").status_code == 422

    # Tag containing "/" can be added and removed cleanly
    assert owner.post(f"/api/clients/{first.id}/tags", json={"tag": "vip/1"}).json() == {"tags": ["vip/1"]}
    assert owner.delete(f"/api/clients/{first.id}/tags/vip/1").json() == {"tags": []}
