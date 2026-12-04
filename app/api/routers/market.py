from datetime import date as Day
from datetime import date
from datetime import date as Date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import MarketDep
from app.api.schemas import MarketCategoryOut, MarketCityOut, MarketSearchOut

router = APIRouter(prefix="/market")
from app.api.schemas import (
    ErrorOut,
    MarketBusinessDetailOut,
    MarketCategoryOut,
    MarketCityOut,
    MarketSearchOut,
)

router = APIRouter(prefix="/market", tags=["market"])


@router.get("/categories")
def list_categories(market: MarketDep) -> list[MarketCategoryOut]:
    return [MarketCategoryOut.model_validate(category) for category in market.categories()]
    return [MarketCategoryOut.model_validate(item) for item in market.categories()]


@router.get("/cities")
def list_cities(market: MarketDep) -> list[MarketCityOut]:
    return [MarketCityOut.model_validate(city) for city in market.cities()]
    return [MarketCityOut.model_validate(item) for item in market.cities()]


@router.get("/search", responses={400: {"model": ErrorOut}})
def search_catalog(
    market: MarketDep,
    q: Annotated[str | None, Query(max_length=100, description="Поиск по услуге, бизнесу и категории")] = None,
    city: Annotated[str | None, Query(description="Слаг города (один из 6 областных центров)")] = None,
    category: Annotated[str | None, Query(description="Слаг категории (одна из 12)")] = None,
    day: Annotated[
        date | None, Query(alias="date", description="Дата YYYY-MM-DD в пределах 30 дней от сегодня")
    ] = None,
    page: Annotated[int, Query(ge=1, description="Номер страницы, от 1")] = 1,
    limit: Annotated[int, Query(ge=1, le=20, description="Размер страницы, 1–20")] = 20,
) -> MarketSearchOut:
    return MarketSearchOut.model_validate(
        market.search(q=q, city=city, category=category, day=day, page=page, limit=limit)
    )


@router.get("/businesses/{slug}", responses={404: {"model": ErrorOut}})
def get_business(slug: str, market: MarketDep) -> MarketBusinessDetailOut:
    return MarketBusinessDetailOut.model_validate(market.business(slug))
from app.api.schemas import BusinessCategoryOut, CategoryOut, CityOut, MarketBusinessOut, MarketSearchOut

router = APIRouter(prefix="/market")


@router.get("/categories")
def list_categories(market: MarketDep) -> list[CategoryOut]:
    return [CategoryOut.model_validate(item) for item in market.categories()]


@router.get("/cities")
def list_cities(market: MarketDep) -> list[CityOut]:
    return [CityOut.model_validate(item) for item in market.cities()]


NO_NUL = r"^[^\x00]*$"


@router.get("/search")
def search_businesses(
    market: MarketDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    city: str | None = None,
    category: str | None = None,
    date: Day | None = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
) -> MarketSearchOut:
    result = market.search(q=q, city=city, category=category, day=date, page=page, limit=limit)
    return MarketSearchOut.model_validate(result)
    q: Annotated[str | None, Query(max_length=100, pattern=NO_NUL)] = None,
    city: Annotated[str | None, Query(max_length=50, pattern=NO_NUL)] = None,
    category: Annotated[str | None, Query(max_length=50, pattern=NO_NUL)] = None,
    date: Date | None = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
) -> MarketSearchOut:
    result = market.search(q=q, city=city, category=category, day=date, page=page, limit=limit)
    return MarketSearchOut(
        items=[
            MarketBusinessOut(
                slug=item.org.slug,
                name=item.org.name,
                description=item.org.description,
                city=CityOut.model_validate(item.org.city) if item.org.city else None,
                address=item.org.address,
                categories=[
                    BusinessCategoryOut(
                        slug=link.category.slug,
                        name=link.category.name,
                        is_primary=link.is_primary,
                    )
                    for link in item.categories
                ],
                min_price=item.min_price,
                services_count=item.services_count,
                nearest_slot=item.nearest_slot,
            )
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        limit=result.limit,
        has_more=result.has_more,
        date_filter_applied=result.date_filter_applied,
    )
