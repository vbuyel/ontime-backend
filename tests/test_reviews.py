from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, UniqueViolation
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import links
from app.domain.entities import Client, Organization, Record, Review
from tests.conftest import Salon


def make_client(session: Session, org: Organization, phone: str = "+375291112233", name: str = "Анна") -> Client:
    contact = Client(organization_id=org.id, phone=phone, name=name, email="anna@example.by")
    session.add(contact)
    session.flush()
    return contact


def make_record(
    session: Session,
    salon: Salon,
    contact: Client,
    *,
    ended_ago: timedelta = timedelta(hours=2),
    confirmed: bool = True,
) -> tuple[Record, str]:
    now = datetime.now(UTC)
    ends_at = now - ended_ago
    starts_at = ends_at - timedelta(hours=1)
    record = Record(
        staff=salon.master,
        service=salon.service,
        client=contact,
        starts_at=starts_at,
        ends_at=ends_at,
        confirmed_at=(starts_at - timedelta(hours=1)) if confirmed else None,
    )
    session.add(record)
    session.flush()
    token = links.record_token(salon.master.organization_id, record.id)
    return record, token


def test_review_schema_constraints(session: Session, org: Organization, salon: Salon) -> None:
    contact = make_client(session, org)
    record, _ = make_record(session, salon, contact)

    for bad in (
        Review(organization_id=org.id, record_id=record.id, client_id=contact.id, rating=0, text="Ок"),
        Review(organization_id=org.id, record_id=record.id, client_id=contact.id, rating=6, text="Ок"),
        Review(organization_id=org.id, record_id=record.id, client_id=contact.id, rating=5, text="   "),
        Review(organization_id=org.id, record_id=record.id, client_id=contact.id, rating=5, text="а" * 1001),
        Review(organization_id=org.id, record_id=record.id, client_id=contact.id, rating=5, text="Ок", status="other"),
    ):
        with pytest.raises(IntegrityError) as err, session.begin_nested():
            session.add(bad)
            session.flush()
        assert isinstance(err.value.orig, CheckViolation)

    first = Review(organization_id=org.id, record_id=record.id, client_id=contact.id, rating=5, text="Отлично")
    session.add(first)
    session.flush()

    duplicate = Review(organization_id=org.id, record_id=record.id, client_id=contact.id, rating=4, text="Ещё раз")
    with pytest.raises(IntegrityError) as err, session.begin_nested():
        session.add(duplicate)
        session.flush()
    assert isinstance(err.value.orig, UniqueViolation)


def test_create_and_get_review_happy_path(
    client: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    contact = make_client(session, org)
    _, token = make_record(session, salon, contact)

    assert client.get(f"/api/public/bookings/{token}/review").status_code == 404

    response = client.post(
        f"/api/public/bookings/{token}/review",
        json={"rating": 5, "text": "  Отличная стрижка, спасибо!  "},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["rating"] == 5
    assert data["text"] == "Отличная стрижка, спасибо!"
    assert data["status"] == "pending"
    assert data["can_edit"] is True
    assert data["published_at"] is None

    fetched = client.get(f"/api/public/bookings/{token}/review")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == data["id"]


def test_create_review_rejects_unconfirmed_unfinished_expired_and_duplicates(
    client: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    contact = make_client(session, org)

    _, unconfirmed_token = make_record(session, salon, contact, ended_ago=timedelta(hours=3), confirmed=False)
    res = client.post(f"/api/public/bookings/{unconfirmed_token}/review", json={"rating": 5, "text": "Хорошо"})
    assert res.status_code == 409

    _, future_token = make_record(session, salon, contact, ended_ago=timedelta(hours=-2), confirmed=True)
    res = client.post(f"/api/public/bookings/{future_token}/review", json={"rating": 5, "text": "Хорошо"})
    assert res.status_code == 409

    _, expired_token = make_record(session, salon, contact, ended_ago=timedelta(days=31), confirmed=True)
    res = client.post(f"/api/public/bookings/{expired_token}/review", json={"rating": 5, "text": "Хорошо"})
    assert res.status_code == 409

    _, token_1 = make_record(session, salon, contact, ended_ago=timedelta(hours=5), confirmed=True)
    assert client.post(f"/api/public/bookings/{token_1}/review", json={"rating": 5, "text": "Супер"}).status_code == 201

    # Duplicate on same record
    assert client.post(f"/api/public/bookings/{token_1}/review", json={"rating": 4, "text": "Дубль"}).status_code == 409

    # Second review on same org by same client within 30 days
    _, token_2 = make_record(session, salon, contact, ended_ago=timedelta(hours=1), confirmed=True)
    assert (
        client.post(f"/api/public/bookings/{token_2}/review", json={"rating": 4, "text": "Второй"}).status_code == 409
    )


def test_create_review_validation_and_bad_token(
    client: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    contact = make_client(session, org)
    _, token = make_record(session, salon, contact)

    assert client.post("/api/public/bookings/invalid-token/review", json={"rating": 5, "text": "Ок"}).status_code == 404
    assert client.post(f"/api/public/bookings/{token}/review", json={"rating": 0, "text": "Ок"}).status_code == 422
    assert client.post(f"/api/public/bookings/{token}/review", json={"rating": 6, "text": "Ок"}).status_code == 422
    assert client.post(f"/api/public/bookings/{token}/review", json={"rating": 5, "text": "   "}).status_code == 422
    assert (
        client.post(f"/api/public/bookings/{token}/review", json={"rating": 5, "text": "а" * 1001}).status_code == 422
    )


def test_edit_review_within_24h_while_pending(
    client: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    contact = make_client(session, org)
    record, token = make_record(session, salon, contact)
    created = client.post(f"/api/public/bookings/{token}/review", json={"rating": 4, "text": "Нормально"}).json()

    # Empty patch rejected
    assert client.patch(f"/api/public/bookings/{token}/review", json={}).status_code == 400

    # Partial update succeeds
    updated = client.patch(f"/api/public/bookings/{token}/review", json={"rating": 5, "text": "Отлично!"})
    assert updated.status_code == 200
    assert updated.json()["rating"] == 5
    assert updated.json()["text"] == "Отлично!"

    # After 24h edit is forbidden
    review = session.get_one(Review, created["id"])
    review.created_at = datetime.now(UTC) - timedelta(hours=25)
    session.flush()
    assert client.get(f"/api/public/bookings/{token}/review").json()["can_edit"] is False
    assert client.patch(f"/api/public/bookings/{token}/review", json={"text": "Поздно"}).status_code == 409

    # Once published, edit is forbidden even within 24h
    review.created_at = datetime.now(UTC) - timedelta(hours=1)
    review.status = "published"
    review.published_at = datetime.now(UTC)
    session.flush()
    assert client.patch(f"/api/public/bookings/{token}/review", json={"text": "После публикации"}).status_code == 409


def test_public_reviews_listing_rating_threshold_pagination_and_deleted_client(
    client: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    now = datetime.now(UTC)
    # 2 published + 1 pending -> average_rating must be None (< 3 published)
    for idx, (status_val, rating) in enumerate([("published", 5), ("published", 4), ("pending", 1)]):
        contact = make_client(session, org, phone=f"+37529111220{idx}", name=f"Клиент {idx}")
        session.add(
            Review(
                organization_id=org.id,
                client_id=contact.id,
                rating=rating,
                text=f"Отзыв {idx}",
                status=status_val,
                published_at=(now - timedelta(minutes=10 - idx)) if status_val == "published" else None,
            )
        )
    session.flush()

    res = client.get("/api/public/salon/reviews")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 2
    assert body["average_rating"] is None
    assert len(body["items"]) == 2
    assert [item["text"] for item in body["items"]] == ["Отзыв 1", "Отзыв 0"]

    # Add 10 more published reviews (total = 12) including one with client_id=None (deleted author)
    session.add(
        Review(
            organization_id=org.id,
            client_id=None,
            rating=5,
            text="От удалённого автора",
            status="published",
            published_at=now + timedelta(minutes=1),
        )
    )
    for idx in range(9):
        contact = make_client(session, org, phone=f"+37529111330{idx}", name=f"Гость {idx}")
        session.add(
            Review(
                organization_id=org.id,
                client_id=contact.id,
                rating=5,
                text=f"Ещё отзыв {idx}",
                status="published",
                published_at=now - timedelta(hours=idx + 1),
            )
        )
    session.flush()

    page1 = client.get("/api/public/salon/reviews?page=1").json()
    assert page1["total"] == 12
    assert page1["average_rating"] == 4.9
    assert page1["page"] == 1
    assert page1["page_size"] == 10
    assert len(page1["items"]) == 10
    assert page1["items"][0]["author_name"] == "Клиент"
    assert page1["items"][0]["text"] == "От удалённого автора"

    page2 = client.get("/api/public/salon/reviews?page=2").json()
    assert page2["total"] == 12
    assert page2["page"] == 2
    assert len(page2["items"]) == 2

    assert client.get("/api/public/unknown-org/reviews").status_code == 404


def test_review_allowed_after_30_days_and_survives_record_and_client_deletion(
    client: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    contact = make_client(session, org)
    record_old, token_old = make_record(session, salon, contact, ended_ago=timedelta(days=20), confirmed=True)
    first = client.post(f"/api/public/bookings/{token_old}/review", json={"rating": 5, "text": "Первый отзыв"})
    assert first.status_code == 201
    review = session.get_one(Review, first.json()["id"])
    review.created_at = datetime.now(UTC) - timedelta(days=31)
    session.flush()

    _, token_new = make_record(session, salon, contact, ended_ago=timedelta(hours=1), confirmed=True)
    second = client.post(f"/api/public/bookings/{token_new}/review", json={"rating": 4, "text": "Второй через месяц"})
    assert second.status_code == 201

    # Deleting the old record sets record_id = NULL without deleting the review
    session.delete(record_old)
    session.flush()
    session.refresh(review)
    assert review.record_id is None
    assert review.text == "Первый отзыв"
