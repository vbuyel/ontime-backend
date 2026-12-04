from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import MarketDep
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
    return [MarketCategoryOut.model_validate(item) for item in market.categories()]


@router.get("/cities")
def list_cities(market: MarketDep) -> list[MarketCityOut]:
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
