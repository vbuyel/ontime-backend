from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient

from app.domain.clock import MINSK
from app.domain.services.market import MockMarketService
from app.main import app


def test_categories_and_cities_match_tz() -> None:
    client = TestClient(app)

    categories = client.get("/api/market/categories")
    assert categories.status_code == 200
    cat_data = categories.json()
    assert len(cat_data) == 12
    assert cat_data[0] == {"slug": "beauty", "name": "Красота"}
    assert cat_data[-1] == {"slug": "other", "name": "Прочее"}

    cities = client.get("/api/market/cities")
    assert cities.status_code == 200
    city_data = cities.json()
    assert [c["slug"] for c in city_data] == ["minsk", "gomel", "brest", "vitebsk", "grodno", "mogilev"]


def test_search_pagination_and_landing_preview() -> None:
    client = TestClient(app)

    page1 = client.get("/api/market/search", params={"limit": 6, "page": 1})
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 12
    assert len(body1["items"]) == 6
    assert body1["has_more"] is True
    assert body1["date_filter_applied"] is True
    assert body1["is_mock"] is True

    page2 = client.get("/api/market/search", params={"limit": 6, "page": 2})
    assert page2.status_code == 200
    body2 = page2.json()
    assert len(body2["items"]) == 6
    assert body2["has_more"] is False
    assert {item["slug"] for item in body1["items"]}.isdisjoint({item["slug"] for item in body2["items"]})


def test_search_filters_and_sorting() -> None:
    client = TestClient(app)

    # Category filter: promoted beauty business comes first, unrated (<3 reviews) comes last
    beauty = client.get("/api/market/search", params={"category": "beauty"}).json()
    slugs = [item["slug"] for item in beauty["items"]]
    assert slugs[0] == "salon-len"
    assert beauty["items"][0]["is_promoted"] is True
    assert slugs[-1] == "cosmo-skin"
    assert beauty["items"][-1]["rating"] is None
    assert beauty["items"][-1]["reviews_count"] == 2

    # City filter
    minsk = client.get("/api/market/search", params={"city": "minsk"}).json()
    assert minsk["total"] > 0
    assert all(item["city"]["slug"] == "minsk" for item in minsk["items"])

    # Query filter by service title
    haircut = client.get("/api/market/search", params={"q": "стрижка"}).json()
    assert {"salon-len", "barbershop-sever"}.issubset({item["slug"] for item in haircut["items"]})

    # Query filter by category name
    pets = client.get("/api/market/search", params={"q": "Животные"}).json()
    assert [item["slug"] for item in pets["items"]] == ["vet-lapa"]


def test_search_date_filter_and_validation() -> None:
    service = MockMarketService()
    # 2026-12-06 is a Sunday (weekday == 6): businesses closed on Sunday must be excluded
    friday_noon = datetime(2026, 12, 4, 12, 0, tzinfo=MINSK)
    sunday = date(2026, 12, 6)
    result = service.search(day=sunday, now=friday_noon)
    slugs = {item.slug for item in result.items}
    assert "dent-belarus" not in slugs
    assert "salon-len" in slugs
    assert all(
        item.next_slot_at is not None and item.next_slot_at.astimezone(MINSK).date() == sunday for item in result.items
    )

    # date=today excludes slots already in the past for the current Minsk clock
    today_result = service.search(day=date(2026, 12, 4), now=friday_noon)
    assert all(item.next_slot_at is not None and item.next_slot_at > friday_noon for item in today_result.items)
    assert "salon-len" not in {item.slug for item in today_result.items}  # 11:30 <= 12:00
    assert "barbershop-sever" in {item.slug for item in today_result.items}  # 14:00 > 12:00

    client = TestClient(app)
    minsk_today = datetime.now(UTC).astimezone(MINSK).date()

    past = client.get("/api/market/search", params={"date": (minsk_today - timedelta(days=1)).isoformat()})
    assert past.status_code == 400
    assert "30 дней" in past.json()["detail"]

    too_far = client.get("/api/market/search", params={"date": (minsk_today + timedelta(days=31)).isoformat()})
    assert too_far.status_code == 400

    bad_city = client.get("/api/market/search", params={"city": "unknown"})
    assert bad_city.status_code == 400
    assert bad_city.json() == {"detail": "Неизвестный город"}

    bad_category = client.get("/api/market/search", params={"category": "unknown"})
    assert bad_category.status_code == 400
    assert bad_category.json() == {"detail": "Неизвестная категория"}

    for params in ({"limit": 21}, {"limit": 0}, {"page": 0}, {"q": "a" * 101}, {"date": "not-a-date"}):
        bad = client.get("/api/market/search", params=params)
        assert bad.status_code == 422
        assert bad.json() == {"detail": "Проверьте правильность заполнения полей"}


def test_search_empty_and_out_of_range_page() -> None:
    client = TestClient(app)

    empty = client.get("/api/market/search", params={"category": "repair"}).json()
    assert empty["items"] == []
    assert empty["total"] == 0
    assert empty["has_more"] is False

    out_of_range = client.get("/api/market/search", params={"page": 3, "limit": 6}).json()
    assert out_of_range["items"] == []
    assert out_of_range["total"] == 12
    assert out_of_range["has_more"] is False


def test_business_detail_and_not_found() -> None:
    client = TestClient(app)

    res = client.get("/api/market/businesses/salon-len")
    assert res.status_code == 200
    data = res.json()
    assert data["slug"] == "salon-len"
    assert data["name"] == "Салон «Лён»"
    assert data["city"] == {"slug": "minsk", "name": "Минск"}
    assert len(data["photos"]) == 2
    assert len(data["services"]) == 4
    assert len(data["staff"]) == 2
    assert data["is_mock"] is True

    missing = client.get("/api/market/businesses/does-not-exist")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Бизнес не найден"}
