from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.entities import Client, Organization, Review, User


def make_review(
    session: Session,
    org: Organization,
    *,
    status: str = "published",
    rating: int = 5,
    text: str = "Всё прошло отлично!",
    client: Client | None = None,
    created_at: datetime | None = None,
) -> Review:
    review = Review(
        organization_id=org.id,
        client_id=client.id if client is not None else None,
        rating=rating,
        text=text,
        status=status,
        created_at=created_at or datetime.now(UTC),
        published_at=datetime.now(UTC) if status == "published" else None,
    )
    session.add(review)
    session.flush()
    return review


def test_owner_can_reply_to_published_review(owner: TestClient, session: Session, org: Organization) -> None:
    customer = Client(organization_id=org.id, phone="+375291112233", name="Анна")
    session.add(customer)
    session.flush()
    review = make_review(session, org, client=customer)

    response = owner.post(f"/api/reviews/{review.id}/reply", json={"text": "  Спасибо за тёплый отзыв!  "})

    assert response.status_code == 201
    body = response.json()
    assert body["review_id"] == review.id
    assert body["text"] == "Спасибо за тёплый отзыв!"
    assert body["created_at"]

    listed = owner.get("/api/reviews")
    assert listed.status_code == 200
    items = listed.json()
    assert len(items) == 1
    assert items[0]["id"] == review.id
    assert items[0]["author_name"] == "Анна"
    assert items[0]["reply"] == body


@pytest.mark.parametrize("reply_text", ["!", "А" * 1000])
def test_reply_accepts_boundary_lengths(
    owner: TestClient, session: Session, org: Organization, reply_text: str
) -> None:
    review = make_review(session, org)

    response = owner.post(f"/api/reviews/{review.id}/reply", json={"text": reply_text})

    assert response.status_code == 201
    assert response.json()["text"] == reply_text


@pytest.mark.parametrize("reply_text", ["", "   \n\t  ", "А" * 1001, "Спасибо\x00!"])
def test_reply_rejects_invalid_text(owner: TestClient, session: Session, org: Organization, reply_text: str) -> None:
    review = make_review(session, org)

    response = owner.post(f"/api/reviews/{review.id}/reply", json={"text": reply_text})

    assert response.status_code == 422


def test_cannot_reply_twice_to_same_review(owner: TestClient, session: Session, org: Organization) -> None:
    review = make_review(session, org)
    first = owner.post(f"/api/reviews/{review.id}/reply", json={"text": "Спасибо!"})
    assert first.status_code == 201

    second = owner.post(f"/api/reviews/{review.id}/reply", json={"text": "Второй ответ"})

    assert second.status_code == 409
    assert second.json()["detail"] == "Ответ на этот отзыв уже опубликован"


@pytest.mark.parametrize("review_status", ["pending", "rejected", "blocked"])
def test_cannot_reply_to_unpublished_review(
    owner: TestClient, session: Session, org: Organization, review_status: str
) -> None:
    review = make_review(session, org, status=review_status)

    response = owner.post(f"/api/reviews/{review.id}/reply", json={"text": "Спасибо!"})

    assert response.status_code == 409
    assert response.json()["detail"] == "Ответить можно только на опубликованный отзыв"


def test_cannot_reply_to_missing_or_foreign_review(owner: TestClient, session: Session) -> None:
    missing = owner.post("/api/reviews/999999/reply", json={"text": "Спасибо!"})
    assert missing.status_code == 404

    other_user = User(email="other@ontime.by", password_hash="x", first_name="В", last_name="Г")
    other_org = Organization(owner=other_user, name="Другой салон", slug="other-salon", unp="190000002")
    session.add(other_org)
    session.flush()
    foreign_review = make_review(session, other_org)

    foreign = owner.post(f"/api/reviews/{foreign_review.id}/reply", json={"text": "Чужой отзыв"})
    assert foreign.status_code == 404


@pytest.mark.parametrize("bad_id", [0, -1, 99999999999999999999])
def test_reply_rejects_out_of_range_review_id(owner: TestClient, bad_id: int) -> None:
    response = owner.post(f"/api/reviews/{bad_id}/reply", json={"text": "Спасибо!"})
    assert response.status_code == 422


def test_unauthenticated_requests_are_rejected(client: TestClient, session: Session, org: Organization) -> None:
    review = make_review(session, org)

    assert client.get("/api/reviews").status_code == 401
    assert client.post(f"/api/reviews/{review.id}/reply", json={"text": "Спасибо!"}).status_code == 401


def test_list_reviews_orders_newest_first_isolates_orgs_and_masks_deleted_author(
    owner: TestClient, session: Session, org: Organization
) -> None:
    now = datetime.now(UTC)
    older = make_review(session, org, text="Старый отзыв", created_at=now - timedelta(days=1))
    newer = make_review(session, org, text="Новый отзыв", status="pending", created_at=now)
    other_user = User(email="other2@ontime.by", password_hash="x", first_name="Д", last_name="Е")
    other_org = Organization(owner=other_user, name="Чужой салон", slug="foreign-salon", unp="190000003")
    session.add(other_org)
    session.flush()
    make_review(session, other_org, text="Чужой отзыв", created_at=now)

    response = owner.get("/api/reviews")

    assert response.status_code == 200
    items = response.json()
    assert [item["id"] for item in items] == [newer.id, older.id]
    assert items[0]["author_name"] == "Клиент"
    assert items[0]["reply"] is None
