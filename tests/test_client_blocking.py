from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.clock import MINSK
from app.domain.entities import Client, Organization, Record, Service, Staff, User, WaitlistEntry
from app.domain.errors import ClientBlocked
from app.domain.services.clients import ClientService
from app.domain.services.waitlist import WaitlistService
from app.domain.workflows.actions import marketing_skip
from app.domain.workflows.nodes import RunContext
from tests.conftest import Salon

HOUR = timedelta(hours=1)


def _future_slot(days: int = 2, hour: int = 10) -> datetime:
    day = (datetime.now(UTC).astimezone(MINSK) + timedelta(days=days)).date()
    return datetime.combine(day, time(hour, 0), MINSK).astimezone(UTC)


def test_list_block_and_unblock_client_api(owner: TestClient, session: Session, org: Organization) -> None:
    anna = Client(organization_id=org.id, phone="+375291111111", name="Анна", email="anna@example.by")
    boris = Client(organization_id=org.id, phone="+375292222222", name="Борис")
    other_user = User(email="other@ontime.by", password_hash="x", first_name="О", last_name="К")
    other_org = Organization(owner=other_user, name="Другой", slug="other-salon", unp="190000099")
    session.add_all([anna, boris, other_org])
    session.flush()
    stranger = Client(organization_id=other_org.id, phone="+375293333333", name="Чужой")
    session.add(stranger)
    session.flush()

    # Block without body
    blocked = owner.post(f"/api/clients/{anna.id}/block")
    assert blocked.status_code == 200
    body = blocked.json()
    assert body["id"] == anna.id
    assert body["is_blocked"] is True
    assert body["blocked_at"] is not None
    assert body["block_reason"] is None
    first_blocked_at = body["blocked_at"]

    # Re-blocking with a reason keeps original blocked_at and updates trimmed reason
    reblocked = owner.post(f"/api/clients/{anna.id}/block", json={"reason": "  Не пришёл дважды  "})
    assert reblocked.status_code == 200
    assert reblocked.json()["blocked_at"] == first_blocked_at
    assert reblocked.json()["block_reason"] == "Не пришёл дважды"

    # Whitespace-only reason clears reason to None
    blank = owner.post(f"/api/clients/{anna.id}/block", json={"reason": "   "})
    assert blank.status_code == 200
    assert blank.json()["block_reason"] is None

    # Reason over 500 chars is rejected with 422
    too_long = owner.post(f"/api/clients/{anna.id}/block", json={"reason": "x" * 501})
    assert too_long.status_code == 422

    # List and filter by blocked status (excludes other org)
    assert len(owner.get("/api/clients").json()) == 2
    assert [c["id"] for c in owner.get("/api/clients", params={"blocked": True}).json()] == [anna.id]
    assert [c["id"] for c in owner.get("/api/clients", params={"blocked": False}).json()] == [boris.id]

    # Cross-org isolation
    assert owner.post(f"/api/clients/{stranger.id}/block").status_code == 404
    assert owner.post(f"/api/clients/{stranger.id}/unblock").status_code == 404
    assert owner.post("/api/clients/999999/block").status_code == 404

    # Unblock clears blocked_at and block_reason (idempotent)
    unblocked = owner.post(f"/api/clients/{anna.id}/unblock")
    assert unblocked.status_code == 200
    assert unblocked.json()["is_blocked"] is False
    assert unblocked.json()["blocked_at"] is None
    assert unblocked.json()["block_reason"] is None
    assert owner.post(f"/api/clients/{anna.id}/unblock").status_code == 200


def test_blocked_client_cannot_book_move_or_join_waitlist(
    owner: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    start = _future_slot(days=2, hour=10)
    later = start + 2 * HOUR
    salon.work(start - HOUR, start + 5 * HOUR)

    # First book while unblocked to have an existing booking token
    created = owner.post(
        "/api/public/salon/bookings",
        json={
            "service_id": salon.service.id,
            "staff_id": salon.master.id,
            "starts_at": start.isoformat(),
            "name": "Иван",
            "phone": "+375291112233",
        },
    )
    assert created.status_code == 201
    token = created.json()["token"]

    client = session.query(Client).filter_by(organization_id=org.id, phone="+375291112233").one()
    # Add an open waitlist entry before blocking
    session.add(
        WaitlistEntry(
            client_id=client.id,
            service_id=salon.service.id,
            staff_id=salon.master.id,
            date=start.astimezone(MINSK).date(),
            time_from=time(9, 0),
            time_to=time(18, 0),
        )
    )
    session.flush()

    assert owner.post(f"/api/clients/{client.id}/block", json={"reason": "Спам"}).status_code == 200

    # New booking is refused with 403
    refused = owner.post(
        "/api/public/salon/bookings",
        json={
            "service_id": salon.service.id,
            "staff_id": salon.master.id,
            "starts_at": later.isoformat(),
            "name": "Иван",
            "phone": client.phone,
        },
    )
    assert refused.status_code == 403
    assert refused.json()["detail"] == ClientBlocked.message

    # Moving existing booking is refused with 403
    moved = owner.post(f"/api/public/bookings/{token}/move", json={"starts_at": later.isoformat()})
    assert moved.status_code == 403
    assert moved.json()["detail"] == ClientBlocked.message

    # Existing booking can still be viewed and cancelled
    assert owner.get(f"/api/public/bookings/{token}").status_code == 200
    assert owner.post(f"/api/public/bookings/{token}/cancel").status_code == 204

    # Joining waitlist is refused with 403
    waitlist_resp = owner.post(
        "/api/public/salon/waitlist",
        json={
            "service_id": salon.service.id,
            "date": start.astimezone(MINSK).date().isoformat(),
            "time_from": "09:00",
            "time_to": "18:00",
            "name": "Иван",
            "phone": client.phone,
        },
    )
    assert waitlist_resp.status_code == 403
    assert waitlist_resp.json()["detail"] == ClientBlocked.message

    # Existing waitlist entries are excluded from matches while blocked
    waitlist_service = WaitlistService(session, ClientService(session))
    assert waitlist_service.matches(org.id, salon.service.id, salon.master.id, start) == []

    # Unblocking restores booking and waitlist matching
    assert owner.post(f"/api/clients/{client.id}/unblock").status_code == 200
    assert len(waitlist_service.matches(org.id, salon.service.id, salon.master.id, start)) == 1
    booking_ok = owner.post(
        "/api/public/salon/bookings",
        json={
            "service_id": salon.service.id,
            "staff_id": salon.master.id,
            "starts_at": later.isoformat(),
            "name": "Иван",
            "phone": client.phone,
        },
    )
    assert booking_ok.status_code == 201


def test_blocked_client_excluded_from_marketing_and_other_org_unaffected(
    session: Session, org: Organization, salon: Salon
) -> None:
    now = datetime.now(UTC)
    client = Client(
        organization_id=org.id,
        phone="+375291112233",
        name="Мария",
        marketing_consent_at=now - timedelta(days=20),
    )
    session.add(client)
    session.flush()
    session.add(
        Record(
            staff=salon.master,
            service=salon.service,
            client=client,
            starts_at=now - timedelta(days=90),
            ends_at=now - timedelta(days=90) + HOUR,
            confirmed_at=now - timedelta(days=91),
        )
    )
    session.flush()

    clients = ClientService(session)
    assert [c.id for c in clients.audience(org.id)] == [client.id]
    assert len(clients.inactive(org.id, now - timedelta(days=30))) == 1

    clients.block(org.id, client.id, reason="Отказ")
    assert clients.audience(org.id) == []
    assert clients.inactive(org.id, now - timedelta(days=30)) == []

    ctx = RunContext(session=session, org=org, variables={}, now=now, toolbox=None, marketing=True)  # type: ignore[arg-type]
    skip = marketing_skip(ctx, client)
    assert skip is not None
    assert skip.reason == "Клиент заблокирован"

    # Blocking in `org` does not block the same phone in another organization
    other_user = User(email="second@ontime.by", password_hash="x", first_name="В", last_name="Г")
    other_org = Organization(owner=other_user, name="Другой салон", slug="second-salon", unp="190000088")
    session.add(other_org)
    session.flush()
    other_service = Service(organization_id=other_org.id, title="Укладка", duration_min=30, price=Decimal(25))
    other_staff = Staff(organization_id=other_org.id, name="Ольга", services=[other_service])
    session.add(other_staff)
    session.flush()
    assert clients.is_blocked(org.id, client.phone) is True
    assert clients.is_blocked(other_org.id, client.phone) is False
    # Can still join waitlist in other_org
    waitlist = WaitlistService(session, clients)
    other_client = waitlist.join(
        other_org.id,
        other_service.id,
        other_staff.id,
        date.today() + timedelta(days=2),
        time(10, 0),
        time(12, 0),
        type("CD", (), {"name": "Мария", "phone": client.phone, "email": None})(),  # type: ignore[arg-type]
        date.today(),
    )
    assert other_client.organization_id == other_org.id


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"blocked_at": None, "block_reason": "Причина без блокировки"},
        {"blocked_at": datetime(2030, 1, 1, tzinfo=UTC), "block_reason": "   "},
        {"blocked_at": datetime(2030, 1, 1, tzinfo=UTC), "block_reason": "x" * 501},
    ],
)
def test_database_enforces_block_constraints(session: Session, org: Organization, bad_fields: dict) -> None:
    session.add(Client(organization_id=org.id, phone="+375291112233", name="Тест", **bad_fields))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
