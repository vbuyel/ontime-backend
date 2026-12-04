from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, UniqueViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_calendar, get_market_cache, vault
from app.domain.clock import MINSK
from app.domain.entities import Category, City, Credential, Organization, OrganizationCategory, Service, Staff, User
from app.domain.errors import CalendarUnavailable
from app.domain.events import EventBus
from app.domain.ports import CalendarEvent, Span
from app.domain.services.calendar_sync import CalendarSyncService
from app.domain.services.credentials import CredentialService
from app.domain.services.market import BusyCache
from app.main import app
from tests.fakes import FakeCalendar


class CountingCalendar(FakeCalendar):
    def __init__(self, fail_busy: Exception | None = None) -> None:
        super().__init__()
        self.busy_calls = 0
        self.fail_busy = fail_busy

    def busy(self, token: str, calendar_ids: list[str], start: datetime, end: datetime) -> dict[str, list[Span]]:
        self.busy_calls += 1
        if self.fail_busy is not None:
            raise self.fail_busy
        return super().busy(token, calendar_ids, start, end)


def _create_business(
    session: Session,
    *,
    index: int,
    name: str,
    slug: str,
    city_slug: str | None = "minsk",
    categories: list[tuple[str, bool]] = (("beauty", True),),
    status: str = "published",
    published_at: datetime | None = None,
    blocked_at: datetime | None = None,
    address: str | None = "г. Минск, ул. Ленина, 1",
    description: str = "Описание бизнеса",
    services: list[tuple[str, int, Decimal, bool]] = (("Стрижка", 60, Decimal("45.00"), True),),
) -> Organization:
    user = User(email=f"biz{index}@ontime.by", password_hash="x", first_name="Иван", last_name="Иванов")
    city = session.scalar(select(City).filter_by(slug=city_slug)) if city_slug else None
    org = Organization(
        owner=user,
        name=name,
        slug=slug,
        unp=f"19000{index:04d}",
        city=city,
        address=address,
        description=description,
        status=status,
        published_at=published_at or datetime(2026, 11, 1, 10, index % 60, tzinfo=UTC),
        blocked_at=blocked_at,
    )
    session.add(org)
    session.flush()
    for cat_slug, is_primary in categories:
        cat = session.scalar(select(Category).filter_by(slug=cat_slug))
        assert cat is not None
        session.add(OrganizationCategory(organization_id=org.id, category_id=cat.id, is_primary=is_primary))
    for title, duration_min, price, is_active in services:
        session.add(
            Service(
                organization_id=org.id,
                title=title,
                duration_min=duration_min,
                price=price,
                is_active=is_active,
            )
        )
    session.flush()
    return org


def _connect_calendar_with_work(
    session: Session,
    org: Organization,
    calendar: FakeCalendar,
    work_day: date,
    start_hour: int = 10,
    end_hour: int = 14,
) -> Staff:
    secret = vault.seal({"refresh_token": f"token-{org.id}"})
    session.add(Credential(organization_id=org.id, kind="google", external_id=f"{org.slug}@gmail.com", secret=secret))
    active_services = [service for service in org.services if service.is_active]
    master = Staff(organization_id=org.id, name="Оксана", services=active_services)
    session.add(master)
    session.flush()
    sync = CalendarSyncService(session, calendar, CredentialService(session, vault, {}), EventBus())
    sync.setup(org.id)
    assert master.calendar is not None
    start = datetime.combine(work_day, time(start_hour, 0), MINSK).astimezone(UTC)
    end = datetime.combine(work_day, time(end_hour, 0), MINSK).astimezone(UTC)
    calendar.put(f"token-{org.id}", master.calendar.hours_calendar_id, "work1", CalendarEvent("Работаю", start, end))
    return master


def test_list_categories_returns_12_in_position_order(client: TestClient) -> None:
    response = client.get("/api/market/categories")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 12
    assert data[0] == {"slug": "beauty", "name": "Красота"}
    assert data[-1] == {"slug": "other", "name": "Прочее"}


def test_list_cities_returns_6_regional_centers(client: TestClient) -> None:
    response = client.get("/api/market/cities")
    assert response.status_code == 200
    data = response.json()
    assert [item["slug"] for item in data] == ["minsk", "gomel", "brest", "vitebsk", "grodno", "mogilev"]
    assert data[0]["name"] == "Минск"


def test_search_returns_only_published_and_unblocked_businesses(client: TestClient, session: Session) -> None:
    _create_business(session, index=1, name="Опубликованный", slug="pub-1", status="published")
    _create_business(session, index=2, name="Черновик", slug="draft-1", status="draft")
    _create_business(session, index=3, name="На модерации", slug="rev-1", status="on_review")
    _create_business(session, index=4, name="Отклонённый", slug="rej-1", status="rejected")
    _create_business(session, index=5, name="Снятый", slug="unpub-1", status="unpublished")
    _create_business(
        session,
        index=6,
        name="Заблокированный",
        slug="blocked-1",
        status="published",
        blocked_at=datetime(2026, 11, 2, tzinfo=UTC),
    )

    response = client.get("/api/market/search")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["has_more"] is False
    assert payload["date_filter_applied"] is True
    assert [item["slug"] for item in payload["items"]] == ["pub-1"]
    item = payload["items"][0]
    assert item["city"] == {"slug": "minsk", "name": "Минск"}
    assert item["categories"] == [{"slug": "beauty", "name": "Красота", "is_primary": True}]
    assert Decimal(item["min_price"]) == Decimal("45.00")
    assert item["services_count"] == 1


def test_search_matches_name_active_service_and_category_case_insensitively(
    client: TestClient, session: Session
) -> None:
    _create_business(
        session,
        index=10,
        name="Барбершоп Бритва",
        slug="britva",
        categories=[("beauty", True)],
        services=[("Мужская стрижка", 45, Decimal("40.00"), True), ("Скрытая услуга", 30, Decimal("10.00"), False)],
    )
    _create_business(
        session,
        index=11,
        name="СТО Мотор",
        slug="sto-motor",
        categories=[("auto", True), ("repair", False)],
        services=[("Шиномонтаж", 60, Decimal("80.00"), True)],
    )
    _create_business(
        session,
        index=12,
        name="Скидка 50% Студия",
        slug="discount-50",
        categories=[("photo-video", True)],
        services=[("Фотосессия", 60, Decimal("100.00"), True)],
    )

    # By business name (case-insensitive)
    assert [i["slug"] for i in client.get("/api/market/search", params={"q": "бритва"}).json()["items"]] == ["britva"]
    # By active service title
    assert [i["slug"] for i in client.get("/api/market/search", params={"q": "шиномонтаж"}).json()["items"]] == [
        "sto-motor"
    ]
    # Inactive service is not matched
    assert client.get("/api/market/search", params={"q": "Скрытая услуга"}).json()["items"] == []
    # By category name
    assert [i["slug"] for i in client.get("/api/market/search", params={"q": "авто"}).json()["items"]] == ["sto-motor"]
    # SQL wildcard `%` is escaped and only matches literal `%`
    assert [i["slug"] for i in client.get("/api/market/search", params={"q": "50%"}).json()["items"]] == ["discount-50"]
    # Whitespace-only query returns all published
    assert client.get("/api/market/search", params={"q": "   "}).json()["total"] == 3


def test_search_filters_by_city_and_category_and_paginates_by_published_at_desc(
    client: TestClient, session: Session
) -> None:
    for i in range(1, 5):
        _create_business(
            session,
            index=20 + i,
            name=f"Салон {i}",
            slug=f"salon-{i}",
            city_slug="minsk",
            categories=[("beauty", True), ("health", False)] if i % 2 == 0 else [("beauty", True)],
            published_at=datetime(2026, 11, i, 12, 0, tzinfo=UTC),
        )
    _create_business(
        session,
        index=29,
        name="Гомель Салон",
        slug="gomel-salon",
        city_slug="gomel",
        categories=[("beauty", True)],
        published_at=datetime(2026, 11, 10, 12, 0, tzinfo=UTC),
    )

    # City + category filter (including secondary category `health`)
    res = client.get("/api/market/search", params={"city": "minsk", "category": "health"}).json()
    assert [item["slug"] for item in res["items"]] == ["salon-4", "salon-2"]
    assert res["total"] == 2

    # Pagination & sorting (newest published_at first)
    page1 = client.get("/api/market/search", params={"city": "minsk", "limit": 2, "page": 1}).json()
    assert [item["slug"] for item in page1["items"]] == ["salon-4", "salon-3"]
    assert (page1["total"], page1["has_more"]) == (4, True)

    page2 = client.get("/api/market/search", params={"city": "minsk", "limit": 2, "page": 2}).json()
    assert [item["slug"] for item in page2["items"]] == ["salon-2", "salon-1"]
    assert (page2["total"], page2["has_more"]) == (4, False)


def test_search_date_filter_checks_google_uses_cache_and_gracefully_degrades(
    client: TestClient, session: Session
) -> None:
    target_day = datetime.now(UTC).astimezone(MINSK).date() + timedelta(days=2)
    org_free = _create_business(
        session,
        index=40,
        name="Свободный салон",
        slug="free-salon",
        published_at=datetime(2026, 11, 5, tzinfo=UTC),
    )
    org_busy = _create_business(
        session,
        index=41,
        name="Занятый салон",
        slug="busy-salon",
        published_at=datetime(2026, 11, 6, tzinfo=UTC),
    )

    calendar = CountingCalendar()
    app.dependency_overrides[get_calendar] = lambda: calendar
    shared_cache = BusyCache()
    app.dependency_overrides[get_market_cache] = lambda: shared_cache

    _connect_calendar_with_work(session, org_free, calendar, target_day, start_hour=10, end_hour=12)
    busy_master = _connect_calendar_with_work(session, org_busy, calendar, target_day, start_hour=10, end_hour=11)
    assert busy_master.calendar is not None
    # Block the entire working window of org_busy
    start = datetime.combine(target_day, time(10, 0), MINSK).astimezone(UTC)
    end = datetime.combine(target_day, time(11, 0), MINSK).astimezone(UTC)
    calendar.put(
        f"token-{org_busy.id}", busy_master.calendar.google_calendar_id, "busy1", CalendarEvent("Занято", start, end)
    )

    first = client.get("/api/market/search", params={"date": target_day.isoformat()})
    assert first.status_code == 200
    data = first.json()
    assert data["date_filter_applied"] is True
    assert [item["slug"] for item in data["items"]] == ["free-salon"]
    assert data["items"][0]["nearest_slot"] is not None
    calls_after_first = calendar.busy_calls
    assert calls_after_first == 2

    # Second identical request hits 60s TTL cache: 0 additional Google calls
    second = client.get("/api/market/search", params={"date": target_day.isoformat()})
    assert second.status_code == 200
    assert [item["slug"] for item in second.json()["items"]] == ["free-salon"]
    assert calendar.busy_calls == calls_after_first

    # When Google is unavailable, date filter is disabled gracefully and DB results are returned
    shared_cache.clear()
    calendar.fail_busy = CalendarUnavailable()
    degraded = client.get("/api/market/search", params={"date": target_day.isoformat()})
    assert degraded.status_code == 200
    degraded_data = degraded.json()
    assert degraded_data["date_filter_applied"] is False
    assert [item["slug"] for item in degraded_data["items"]] == ["busy-salon", "free-salon"]
    assert all(item["nearest_slot"] is None for item in degraded_data["items"])

    # When Google is unavailable without date filter, short-circuit after the first failing call
    shared_cache.clear()
    calendar.busy_calls = 0
    no_date_degraded = client.get("/api/market/search")
    assert no_date_degraded.status_code == 200
    assert calendar.busy_calls == 1
    assert all(item["nearest_slot"] is None for item in no_date_degraded.json()["items"])


def test_search_validation_errors(client: TestClient) -> None:
    today = datetime.now(UTC).astimezone(MINSK).date()

    bad_city = client.get("/api/market/search", params={"city": "unknown-city"})
    assert bad_city.status_code == 400
    assert bad_city.json() == {"detail": "Город не найден"}

    bad_cat = client.get("/api/market/search", params={"category": "unknown-cat"})
    assert bad_cat.status_code == 400
    assert bad_cat.json() == {"detail": "Категория не найдена"}

    past_date = client.get("/api/market/search", params={"date": (today - timedelta(days=1)).isoformat()})
    assert past_date.status_code == 400
    assert past_date.json() == {"detail": "Дата должна быть в пределах 30 дней от сегодня"}

    far_date = client.get("/api/market/search", params={"date": (today + timedelta(days=31)).isoformat()})
    assert far_date.status_code == 400
    assert far_date.json() == {"detail": "Дата должна быть в пределах 30 дней от сегодня"}

    assert client.get("/api/market/search", params={"q": "a" * 101}).status_code == 422
    assert client.get("/api/market/search", params={"q": "a\x00b"}).status_code == 422
    assert client.get("/api/market/search", params={"limit": 21}).status_code == 422
    assert client.get("/api/market/search", params={"page": 0}).status_code == 422
    assert client.get("/api/market/search", params={"page": 100_001}).status_code == 422


def test_database_constraints_for_catalog_schema(session: Session, org: Organization) -> None:
    # Invalid status is rejected by CHECK constraint
    with pytest.raises(IntegrityError) as err, session.begin_nested():
        org.status = "invalid"
        session.flush()
    assert isinstance(err.value.orig, CheckViolation)

    # Two primary categories for the same organization are rejected by partial UNIQUE index
    beauty = session.scalar(select(Category).filter_by(slug="beauty"))
    health = session.scalar(select(Category).filter_by(slug="health"))
    assert beauty is not None and health is not None
    session.add(OrganizationCategory(organization_id=org.id, category_id=beauty.id, is_primary=True))
    session.flush()
    with pytest.raises(IntegrityError) as err, session.begin_nested():
        session.add(OrganizationCategory(organization_id=org.id, category_id=health.id, is_primary=True))
        session.flush()
    assert isinstance(err.value.orig, UniqueViolation)
