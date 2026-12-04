from datetime import date as Date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import MarketDep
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
