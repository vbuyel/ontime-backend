from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, UniqueViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_calendar, occupancy_cache, vault
from app.domain.clock import MINSK
from app.domain.entities import (
    Category,
    City,
    Credential,
    Organization,
    OrganizationCategory,
    Service,
    Staff,
    User,
)
from app.domain.errors import CalendarUnavailable
from app.domain.events import EventBus
from app.domain.ports import CalendarEvent, Span
from app.domain.services.calendar_sync import CalendarSyncService
from app.domain.services.credentials import CredentialService
from app.main import app
from tests.fakes import FakeCalendar


class CountingCalendar(FakeCalendar):
    def __init__(self, *, fail_busy: bool = False) -> None:
        super().__init__()
        self.busy_calls = 0
        self.fail_busy = fail_busy

    def busy(self, token: str, calendar_ids: list[str], start: datetime, end: datetime) -> dict[str, list[Span]]:
        self.busy_calls += 1
        if self.fail_busy:
            raise CalendarUnavailable
        return super().busy(token, calendar_ids, start, end)


@pytest.fixture(autouse=True)
def _clear_occupancy_cache() -> None:
    occupancy_cache.clear()


def _make_org(
    session: Session,
    *,
    idx: int,
    name: str,
    slug: str,
    city_slug: str | None = "minsk",
    categories: Sequence[tuple[str, bool]] = (("beauty", True),),
    status: str = "published",
    published_at: datetime | None = None,
    blocked_at: datetime | None = None,
    description: str = "Описание бизнеса",
    address: str | None = "г. Минск, ул. Ленина, 1",
    services: Sequence[tuple[str, int, Decimal, bool]] = (),
) -> Organization:
    user = User(
        email=f"owner{idx}@ontime.by",
        password_hash="x",
        first_name="Имя",
        last_name="Фамилия",
    )
    city = session.scalar(select(City).filter_by(slug=city_slug)) if city_slug else None
    org = Organization(
        owner=user,
        name=name,
        slug=slug,
        unp=f"19000{idx:04d}",
        city_id=city.id if city else None,
        description=description,
        address=address,
        status=status,
        published_at=published_at,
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


def _connect_calendar(
    session: Session,
    org: Organization,
    calendar: FakeCalendar,
    service: Service,
    work_spans: Sequence[tuple[datetime, datetime]],
    busy_spans: Sequence[tuple[datetime, datetime]] = (),
) -> Staff:
    secret = vault.seal({"refresh_token": f"r-{org.id}"})
    session.add(Credential(organization_id=org.id, kind="google", external_id=f"org{org.id}@gmail.com", secret=secret))
    master = Staff(organization_id=org.id, name="Оксана", services=[service])
    session.add(master)
    session.flush()
    sync = CalendarSyncService(session, calendar, CredentialService(session, vault, {}), EventBus())
    sync.setup(org.id)
    assert master.calendar is not None
    for i, (start, end) in enumerate(work_spans):
        calendar.put(
            f"r-{org.id}", master.calendar.hours_calendar_id, f"h{org.id}-{i}", CalendarEvent("Работа", start, end)
        )
    for i, (start, end) in enumerate(busy_spans):
        calendar.put(
            f"r-{org.id}", master.calendar.google_calendar_id, f"b{org.id}-{i}", CalendarEvent("Занято", start, end)
        )
    return master


def test_categories_and_cities_reference_lists(client: TestClient) -> None:
    cats = client.get("/api/market/categories")
    assert cats.status_code == 200
    cat_data = cats.json()
    assert len(cat_data) == 12
    assert cat_data[0] == {"slug": "beauty", "name": "Красота", "position": 1}
    assert cat_data[-1] == {"slug": "other", "name": "Прочее", "position": 12}

    cities = client.get("/api/market/cities")
    assert cities.status_code == 200
    city_slugs = [c["slug"] for c in cities.json()]
    assert city_slugs == ["minsk", "gomel", "brest", "vitebsk", "grodno", "mogilev"]


def test_search_visibility_ordering_and_min_price(client: TestClient, session: Session) -> None:
    now = datetime.now(UTC)
    _make_org(
        session,
        idx=1,
        name="Старый салон",
        slug="old-salon",
        published_at=now - timedelta(days=2),
        services=[
            ("Стрижка", 60, Decimal("45.00"), True),
            ("Архивная услуга", 30, Decimal("5.00"), False),
        ],
    )
    _make_org(
        session,
        idx=2,
        name="Новый салон",
        slug="new-salon",
        published_at=now - timedelta(hours=1),
        services=[("Маникюр", 60, Decimal("30.00"), True)],
    )
    _make_org(session, idx=3, name="Черновик", slug="draft-salon", status="draft", published_at=now)
    _make_org(session, idx=4, name="На модерации", slug="review-salon", status="on_review", published_at=now)
    _make_org(session, idx=5, name="Скрыт", slug="unpub-salon", status="unpublished", published_at=now)
    _make_org(
        session,
        idx=6,
        name="Заблокирован",
        slug="blocked-salon",
        status="published",
        published_at=now,
        blocked_at=now,
    )

    resp = client.get("/api/market/search")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert body["page"] == 1
    assert body["limit"] == 20
    assert body["has_more"] is False
    assert body["date_filter_applied"] is False
    assert [item["slug"] for item in body["items"]] == ["new-salon", "old-salon"]
    assert body["items"][0]["min_price"] == "30.00"
    assert body["items"][1]["min_price"] == "45.00"
    assert body["items"][0]["city"] == {"slug": "minsk", "name": "Минск"}
    assert body["items"][0]["categories"] == [{"slug": "beauty", "name": "Красота", "is_primary": True}]


def test_search_by_query_city_category_and_like_escape(client: TestClient, session: Session) -> None:
    now = datetime.now(UTC)
    _make_org(
        session,
        idx=10,
        name="Барбершоп Бритва",
        slug="barber-britva",
        city_slug="minsk",
        categories=[("beauty", True)],
        published_at=now,
        services=[
            ("Мужская стрижка", 45, Decimal("40.00"), True),
            ("Секретная неактивная", 30, Decimal("10.00"), False),
        ],
    )
    _make_org(
        session,
        idx=11,
        name="Автосервис Мотор",
        slug="auto-motor",
        city_slug="gomel",
        categories=[("auto", True), ("repair", False)],
        published_at=now - timedelta(hours=1),
        services=[("Замена масла", 60, Decimal("80.00"), True)],
    )

    # Search by org name
    r = client.get("/api/market/search", params={"q": "бритва"})
    assert [i["slug"] for i in r.json()["items"]] == ["barber-britva"]

    # Search by active service title
    r = client.get("/api/market/search", params={"q": "масла"})
    assert [i["slug"] for i in r.json()["items"]] == ["auto-motor"]

    # Inactive service must NOT match
    r = client.get("/api/market/search", params={"q": "Секретная"})
    assert r.json()["items"] == []

    # Search by category name
    r = client.get("/api/market/search", params={"q": "Ремонт"})
    assert [i["slug"] for i in r.json()["items"]] == ["auto-motor"]

    # SQL LIKE wildcard must be escaped
    r = client.get("/api/market/search", params={"q": "%"})
    assert r.json()["items"] == []

    # City & category filters
    r = client.get("/api/market/search", params={"city": "gomel", "category": "repair"})
    assert [i["slug"] for i in r.json()["items"]] == ["auto-motor"]

    r = client.get("/api/market/search", params={"city": "minsk", "category": "auto"})
    assert r.json()["items"] == []

    # Invalid city/category
    assert client.get("/api/market/search", params={"city": "unknown"}).status_code == 400
    assert client.get("/api/market/search", params={"category": "unknown"}).status_code == 400


def test_search_pagination_and_validation(client: TestClient, session: Session) -> None:
    now = datetime.now(UTC)
    for i in range(1, 8):
        _make_org(
            session,
            idx=20 + i,
            name=f"Бизнес {i}",
            slug=f"biz-{i}",
            published_at=now - timedelta(minutes=10 - i),
        )

    r1 = client.get("/api/market/search", params={"page": 1, "limit": 6})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["total"] == 7
    assert len(d1["items"]) == 6
    assert d1["has_more"] is True

    r2 = client.get("/api/market/search", params={"page": 2, "limit": 6})
    d2 = r2.json()
    assert len(d2["items"]) == 1
    assert d2["has_more"] is False

    assert client.get("/api/market/search", params={"limit": 21}).status_code == 422
    assert client.get("/api/market/search", params={"page": 0}).status_code == 422
    assert client.get("/api/market/search", params={"page": 10**18}).status_code == 422
    assert client.get("/api/market/search", params={"q": "а" * 101}).status_code == 422
    assert client.get("/api/market/search", params={"q": "foo\x00bar"}).status_code == 400


def test_search_date_filter_cache_and_google_fallback(client: TestClient, session: Session) -> None:
    tomorrow = datetime.now(UTC).astimezone(MINSK).date() + timedelta(days=1)
    work_start = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 10, 0, tzinfo=MINSK)
    work_end = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 12, 0, tzinfo=MINSK)

    org_free = _make_org(
        session,
        idx=30,
        name="Свободный салон",
        slug="free-salon",
        published_at=datetime.now(UTC),
    )
    svc_free = Service(organization_id=org_free.id, title="Стрижка", duration_min=60, price=Decimal("45.00"))
    session.add(svc_free)

    org_busy = _make_org(
        session,
        idx=31,
        name="Занятый салон",
        slug="busy-salon",
        published_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    svc_busy = Service(organization_id=org_busy.id, title="Стрижка", duration_min=60, price=Decimal("45.00"))
    session.add(svc_busy)
    session.flush()

    cal = CountingCalendar()
    app.dependency_overrides[get_calendar] = lambda: cal
    _connect_calendar(session, org_free, cal, svc_free, work_spans=[(work_start, work_end)])
    _connect_calendar(
        session,
        org_busy,
        cal,
        svc_busy,
        work_spans=[(work_start, work_end)],
        busy_spans=[(work_start, work_end)],
    )

    # First search populates the 60s cache
    r1 = client.get("/api/market/search", params={"date": tomorrow.isoformat()})
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["date_filter_applied"] is True
    assert body1["total"] == 1
    assert [i["slug"] for i in body1["items"]] == ["free-salon"]
    assert datetime.fromisoformat(body1["items"][0]["nearest_slot"]) == work_start
    calls_after_first = cal.busy_calls
    assert calls_after_first == 2

    # Second search hits cache — zero additional Google freeBusy calls
    r2 = client.get("/api/market/search", params={"date": tomorrow.isoformat()})
    assert r2.status_code == 200
    assert cal.busy_calls == calls_after_first

    # Date out of 30-day horizon or in the past -> 400
    yesterday = datetime.now(UTC).astimezone(MINSK).date() - timedelta(days=1)
    too_far = datetime.now(UTC).astimezone(MINSK).date() + timedelta(days=31)
    assert client.get("/api/market/search", params={"date": yesterday.isoformat()}).status_code == 400
    assert client.get("/api/market/search", params={"date": too_far.isoformat()}).status_code == 400

    # When Google Calendar fails, date filter gracefully disables itself
    occupancy_cache.clear()
    failing_cal = CountingCalendar(fail_busy=True)
    app.dependency_overrides[get_calendar] = lambda: failing_cal
    r_fallback = client.get("/api/market/search", params={"date": tomorrow.isoformat()})
    assert r_fallback.status_code == 200
    fb = r_fallback.json()
    assert fb["date_filter_applied"] is False
    assert fb["total"] == 2
    assert [i["slug"] for i in fb["items"]] == ["free-salon", "busy-salon"]
    assert all(i["nearest_slot"] is None for i in fb["items"])
    # Fallback must not retry Google Calendar for `today` after detecting outage.
    assert failing_cal.busy_calls == 2


def test_catalog_schema_constraints(session: Session) -> None:
    user = User(email="schema@ontime.by", password_hash="x", first_name="А", last_name="Б")
    bad_org = Organization(owner=user, name="Плохой", slug="bad-status", unp="190009999", status="invalid")
    session.add(bad_org)
    with pytest.raises(IntegrityError) as err:
        session.flush()
    assert isinstance(err.value.orig, CheckViolation)
    session.rollback()

    org = _make_org(session, idx=40, name="Категории", slug="cat-check", categories=[("beauty", True)])
    second_cat = session.scalar(select(Category).filter_by(slug="health"))
    assert second_cat is not None
    session.add(OrganizationCategory(organization_id=org.id, category_id=second_cat.id, is_primary=True))
    with pytest.raises(IntegrityError) as err2:
        session.flush()
    assert isinstance(err2.value.orig, UniqueViolation)
