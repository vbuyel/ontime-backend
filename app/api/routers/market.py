from datetime import date as Day
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import MarketDep
from app.api.schemas import MarketCategoryOut, MarketCityOut, MarketSearchOut

router = APIRouter(prefix="/market")


@router.get("/categories")
def list_categories(market: MarketDep) -> list[MarketCategoryOut]:
    return [MarketCategoryOut.model_validate(category) for category in market.categories()]


@router.get("/cities")
def list_cities(market: MarketDep) -> list[MarketCityOut]:
    return [MarketCityOut.model_validate(city) for city in market.cities()]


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
