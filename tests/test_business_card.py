from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Lock

import pytest
from cachetools import TTLCache
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, UniqueViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_slots_cache
from app.config import settings
from app.domain.entities import (
    Category,
    City,
    Client,
    Organization,
    OrganizationCategory,
    Photo,
    Review,
    ReviewReply,
    Service,
    Staff,
    User,
)
from app.domain.ports import CalendarEvent
from app.main import app
from tests.conftest import Salon

NOON = datetime(2030, 1, 15, 9, tzinfo=UTC)  # 12:00 in Minsk


def test_seeded_cities_and_categories(session: Session) -> None:
    cities = list(session.scalars(select(City.slug)))
    categories = list(session.scalars(select(Category.slug).order_by(Category.position)))
    assert set(cities) == {"minsk", "gomel", "brest", "vitebsk", "grodno", "mogilev"}
    assert len(categories) == 12
    assert categories[0] == "beauty" and categories[-1] == "other"


def test_minimal_business_card_and_404(client: TestClient, org: Organization) -> None:
    resp = client.get("/api/public/salon")
    assert resp.status_code == 200
    data = resp.json()
    assert data == {
        "name": "Салон",
        "slug": "salon",
        "description": "",
        "address": None,
        "phone": None,
        "city": None,
        "categories": [],
        "photos": [],
        "services": [],
        "staff": [],
        "rating": None,
        "reviews_count": 0,
        "ai_voice": True,
    }

    missing = client.get("/api/public/no-such-business")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Организация не найдена"}


def test_full_business_card_fields_ordering_and_filtering(
    client: TestClient, session: Session, org: Organization
) -> None:
    minsk = session.scalar(select(City).filter_by(slug="minsk"))
    beauty = session.scalar(select(Category).filter_by(slug="beauty"))
    health = session.scalar(select(Category).filter_by(slug="health"))
    assert minsk and beauty and health

    org.city_id = minsk.id
    org.address = "г. Минск, пр. Независимости, 10"
    org.phone = "+375291112233"
    org.description = "Современная студия красоты в центре Минска с опытными мастерами."

    # Secondary added first, primary added second -> primary must still come first in response
    session.add_all(
        [
            OrganizationCategory(organization_id=org.id, category_id=beauty.id, is_primary=False),
            OrganizationCategory(organization_id=org.id, category_id=health.id, is_primary=True),
        ]
    )
    session.add_all(
        [
            Photo(
                organization_id=org.id, storage_key="salon/2.webp", position=2, width=800, height=600, size_bytes=120
            ),
            Photo(
                organization_id=org.id, storage_key="salon/0.webp", position=0, width=1200, height=900, size_bytes=200
            ),
            Photo(
                organization_id=org.id, storage_key="salon/1.webp", position=1, width=1000, height=800, size_bytes=150
            ),
        ]
    )

    active_svc = Service(
        organization_id=org.id, title="Стрижка", duration_min=60, price=Decimal("45.00"), is_active=True
    )
    inactive_svc = Service(
        organization_id=org.id, title="Архив", duration_min=30, price=Decimal("10.00"), is_active=False
    )
    master_ok = Staff(organization_id=org.id, name="Оксана", is_active=True, services=[active_svc, inactive_svc])
    master_no_active = Staff(organization_id=org.id, name="Без активных", is_active=True, services=[inactive_svc])
    master_inactive = Staff(organization_id=org.id, name="Уволен", is_active=False, services=[active_svc])
    session.add_all([active_svc, inactive_svc, master_ok, master_no_active, master_inactive])
    session.flush()

    resp = client.get("/api/public/salon")
    assert resp.status_code == 200
    data = resp.json()
    assert data["description"] == org.description
    assert data["address"] == org.address
    assert data["phone"] == org.phone
    assert data["city"] == {"id": minsk.id, "name": "Минск", "slug": "minsk"}
    assert [c["slug"] for c in data["categories"]] == ["health", "beauty"]
    assert data["categories"][0]["is_primary"] is True
    assert data["categories"][1]["is_primary"] is False
    assert [p["position"] for p in data["photos"]] == [0, 1, 2]
    assert data["photos"][0]["url"] == f"/api/public/salon/photos/{data['photos'][0]['id']}"
    assert [s["title"] for s in data["services"]] == ["Стрижка"]
    assert data["staff"] == [{"id": master_ok.id, "name": "Оксана", "service_ids": [active_svc.id]}]


def test_rating_threshold_and_reviews_pagination(client: TestClient, session: Session, org: Organization) -> None:
    anna = Client(organization_id=org.id, name="Анна", phone="+375291112233")
    session.add(anna)
    session.flush()

    now = datetime(2030, 1, 10, 12, tzinfo=UTC)
    # 2 published + 1 pending + 1 rejected + 1 blocked -> still < 3 published -> rating must be None ("Новый")
    r1 = Review(
        organization_id=org.id, client_id=anna.id, rating=5, text="Отлично!", status="published", published_at=now
    )
    r2 = Review(
        organization_id=org.id,
        client_id=None,
        rating=5,
        text="Прекрасно!",
        status="published",
        published_at=now + timedelta(hours=1),
    )
    session.add_all(
        [
            r1,
            r2,
            Review(organization_id=org.id, client_id=anna.id, rating=1, text="На модерации", status="pending"),
            Review(organization_id=org.id, client_id=anna.id, rating=1, text="Отклонён", status="rejected"),
            Review(
                organization_id=org.id,
                client_id=anna.id,
                rating=1,
                text="Заблокирован",
                status="blocked",
                block_reason="Спам",
            ),
        ]
    )
    session.flush()

    card_before = client.get("/api/public/salon").json()
    assert card_before["reviews_count"] == 2
    assert card_before["rating"] is None

    # 3rd published review crosses threshold -> (5 + 5 + 4) / 3 = 4.7
    r3 = Review(
        organization_id=org.id,
        client_id=anna.id,
        rating=4,
        text="Хорошо, но немного ждала",
        status="published",
        published_at=now + timedelta(hours=2),
    )
    session.add(r3)
    session.flush()
    session.add(ReviewReply(review_id=r3.id, text="Спасибо за отзыв, учтём!"))
    session.flush()

    card_after = client.get("/api/public/salon").json()
    assert card_after["reviews_count"] == 3
    assert card_after["rating"] == 4.7

    # Paginated reviews: newest published_at first
    page1 = client.get("/api/public/salon/reviews", params={"page": 1, "limit": 2})
    assert page1.status_code == 200
    body1 = page1.json()
    assert (body1["total"], body1["page"], body1["limit"], body1["pages"]) == (3, 1, 2, 2)
    assert [item["id"] for item in body1["items"]] == [r3.id, r2.id]
    assert body1["items"][0]["author_name"] == "Анна"
    assert body1["items"][0]["reply"]["text"] == "Спасибо за отзыв, учтём!"
    assert body1["items"][1]["author_name"] == "Клиент"
    assert body1["items"][1]["reply"] is None

    page2 = client.get("/api/public/salon/reviews", params={"page": 2, "limit": 2}).json()
    assert [item["id"] for item in page2["items"]] == [r1.id]

    assert client.get("/api/public/salon/reviews", params={"page": 0}).status_code == 422
    assert client.get("/api/public/salon/reviews", params={"limit": 100}).status_code == 422


def test_photo_serving_and_isolation(
    client: TestClient, session: Session, org: Organization, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "storage_path", str(tmp_path))
    img_dir = tmp_path / "salon"
    img_dir.mkdir()
    img_file = img_dir / "cover.webp"
    img_file.write_bytes(b"RIFF\x00\x00\x00\x00WEBP")

    other_user = User(email="other@ontime.by", password_hash="x", first_name="И", last_name="П")
    other_org = Organization(owner=other_user, name="Другой", slug="other-salon", unp="190000002")
    session.add(other_org)
    session.flush()

    photo = Photo(
        organization_id=org.id, storage_key="salon/cover.webp", position=0, width=100, height=100, size_bytes=12
    )
    traversal_photo = Photo(
        organization_id=org.id, storage_key="../secret.txt", position=1, width=100, height=100, size_bytes=12
    )
    other_photo = Photo(
        organization_id=other_org.id, storage_key="salon/cover.webp", position=0, width=100, height=100, size_bytes=12
    )
    session.add_all([photo, traversal_photo, other_photo])
    session.flush()

    ok = client.get(f"/api/public/salon/photos/{photo.id}")
    assert ok.status_code == 200
    assert ok.content == b"RIFF\x00\x00\x00\x00WEBP"
    assert "max-age=86400" in ok.headers["cache-control"]

    # Cross-org access and path traversal are both rejected with 404
    assert client.get(f"/api/public/salon/photos/{other_photo.id}").status_code == 404
    assert client.get(f"/api/public/salon/photos/{traversal_photo.id}").status_code == 404
    assert client.get("/api/public/salon/photos/999999").status_code == 404


def test_slots_cache_on_read_and_bypass_on_booking(client: TestClient, salon: Salon) -> None:
    salon.work(NOON - timedelta(hours=2), NOON + timedelta(hours=3))
    cache_pair = (TTLCache(maxsize=64, ttl=60), Lock())
    app.dependency_overrides[get_slots_cache] = lambda: cache_pair

    query = {"service_id": salon.service.id, "day": "2030-01-15"}
    first = [slot["starts_at"][11:16] for slot in client.get("/api/public/salon/slots", params=query).json()]
    assert "09:00" in first

    # Calendar becomes busy at NOON (09:00 UTC); cached read still sees 09:00 within 60s
    calendar_id = salon.master.calendar.google_calendar_id
    salon.calendar.edit(calendar_id, "busy", CalendarEvent("Занято", NOON, NOON + timedelta(hours=1)))
    cached = [slot["starts_at"][11:16] for slot in client.get("/api/public/salon/slots", params=query).json()]
    assert "09:00" in cached

    # Booking MUST bypass cache and reject the newly busy slot with 409
    attempt = client.post(
        "/api/public/salon/bookings",
        json={
            "service_id": salon.service.id,
            "staff_id": salon.master.id,
            "starts_at": NOON.isoformat(),
            "name": "Анна",
            "phone": "+375291112233",
        },
    )
    assert attempt.status_code == 409

    # Booking a free slot invalidates cache so subsequent read reflects live state
    earlier = NOON - timedelta(hours=2)  # 07:00 UTC
    booked = client.post(
        "/api/public/salon/bookings",
        json={
            "service_id": salon.service.id,
            "staff_id": salon.master.id,
            "starts_at": earlier.isoformat(),
            "name": "Анна",
            "phone": "+375291112233",
        },
    )
    assert booked.status_code == 201
    after = [slot["starts_at"][11:16] for slot in client.get("/api/public/salon/slots", params=query).json()]
    assert "07:00" not in after and "09:00" not in after


def test_owner_patch_updates_card_fields(owner: TestClient) -> None:
    resp = owner.patch(
        "/api/org",
        json={
            "description": "Описание салона",
            "address": "г. Минск, ул. Ленина, 5",
            "phone": "+375293334455",
        },
    )
    assert resp.status_code == 200
    card = owner.get("/api/public/salon").json()
    assert card["description"] == "Описание салона"
    assert card["address"] == "г. Минск, ул. Ленина, 5"
    assert card["phone"] == "+375293334455"


def test_db_constraints_for_business_card(session: Session, org: Organization) -> None:
    beauty = session.scalar(select(Category).filter_by(slug="beauty"))
    health = session.scalar(select(Category).filter_by(slug="health"))
    assert beauty and health

    session.add(OrganizationCategory(organization_id=org.id, category_id=beauty.id, is_primary=True))
    session.flush()
    with pytest.raises(IntegrityError) as err, session.begin_nested():
        session.add(OrganizationCategory(organization_id=org.id, category_id=health.id, is_primary=True))
        session.flush()
    assert isinstance(err.value.orig, UniqueViolation)

    with pytest.raises(IntegrityError) as err, session.begin_nested():
        session.add(Photo(organization_id=org.id, storage_key="x.jpg", position=10, width=10, height=10, size_bytes=10))
        session.flush()
    assert isinstance(err.value.orig, CheckViolation)

    with pytest.raises(IntegrityError) as err, session.begin_nested():
        session.add(Review(organization_id=org.id, rating=6, text="Неверный рейтинг"))
        session.flush()
    assert isinstance(err.value.orig, CheckViolation)
