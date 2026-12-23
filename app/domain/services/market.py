import logging
import threading
from collections import defaultdict
from collections.abc import MutableMapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.domain.clock import MINSK
from app.domain.entities import Category, City, Organization, OrganizationCategory, Service, Staff
from app.domain.errors import DomainError
from app.domain.ports import Span
from app.domain.services.booking import free_slots
from app.domain.services.calendar_sync import CalendarSyncService

log = logging.getLogger(__name__)

MAX_DATE_HORIZON_DAYS = 30
MAX_DATE_CANDIDATES = 50


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True)
class MarketBusinessCategory:
    slug: str
    name: str
    is_primary: bool


@dataclass(frozen=True)
class MarketBusinessItem:
    id: int
    name: str
    slug: str
    description: str
    address: str | None
    city: City | None
    categories: list[MarketBusinessCategory]
    min_price: Decimal | None
    rating: float | None
    reviews_count: int
    cover_url: str | None
    nearest_slot: datetime | None
    is_promoted: bool
    published_at: datetime | None


@dataclass(frozen=True)
class MarketSearchResult:
    items: list[MarketBusinessItem]
    total: int
    page: int
    limit: int
    has_more: bool
    date_filter_applied: bool


class MarketService:
    """Public business catalog and search. Returns only published, unblocked organizations.
    Date filtering checks at most 50 candidates using a 60s in-memory occupancy cache and disables itself cleanly if
    Google Calendar is unavailable."""

    def __init__(
        self,
        session: Session,
        calendars: CalendarSyncService,
        occupancy_cache: MutableMapping[tuple[int, str, date], list[Span]],
        cache_lock: threading.Lock,
    ) -> None:
        self.session = session
        self.calendars = calendars
        self.occupancy_cache = occupancy_cache
        self.cache_lock = cache_lock

    def categories(self) -> list[Category]:
        return list(self.session.scalars(select(Category).order_by(Category.position)))

    def cities(self) -> list[City]:
        return list(self.session.scalars(select(City).order_by(City.id)))

    def search(
        self,
        *,
        q: str | None = None,
        city: str | None = None,
        category: str | None = None,
        day: date | None = None,
        page: int = 1,
        limit: int = 20,
    ) -> MarketSearchResult:
        if any(value is not None and "\x00" in value for value in (q, city, category)):
            raise DomainError("Проверьте правильность заполнения полей")

        today = datetime.now(UTC).astimezone(MINSK).date()
        if day is not None and not (today <= day <= today + timedelta(days=MAX_DATE_HORIZON_DAYS)):
            raise DomainError(f"Дата должна быть в пределах {MAX_DATE_HORIZON_DAYS} дней от сегодня")

        query = select(Organization).where(
            Organization.status == "published",
            Organization.blocked_at.is_(None),
        )

        if city:
            city_row = self.session.scalar(select(City).filter_by(slug=city))
            if city_row is None:
                raise DomainError("Указанный город не найден")
            query = query.where(Organization.city_id == city_row.id)

        if category:
            category_row = self.session.scalar(select(Category).filter_by(slug=category))
            if category_row is None:
                raise DomainError("Указанная категория не найдена")
            query = query.where(
                exists(
                    select(1).where(
                        OrganizationCategory.organization_id == Organization.id,
                        OrganizationCategory.category_id == category_row.id,
                    )
                )
            )

        term = q.strip() if q else ""
        if term:
            pattern = f"%{_escape_like(term)}%"
            matches_service = exists(
                select(1).where(
                    Service.organization_id == Organization.id,
                    Service.is_active.is_(True),
                    Service.title.ilike(pattern, escape="\\"),
                )
            )
            matches_category = exists(
                select(1)
                .select_from(OrganizationCategory)
                .join(Category, Category.id == OrganizationCategory.category_id)
                .where(
                    OrganizationCategory.organization_id == Organization.id,
                    Category.name.ilike(pattern, escape="\\"),
                )
            )
            query = query.where(
                or_(
                    Organization.name.ilike(pattern, escape="\\"),
                    matches_service,
                    matches_category,
                )
            )

        eager = (
            selectinload(Organization.city),
            selectinload(Organization.organization_categories).selectinload(OrganizationCategory.category),
        )
        ordered = query.options(*eager).order_by(Organization.published_at.desc().nulls_last(), Organization.id.desc())
        offset = (page - 1) * limit
        nearest_by_org: dict[int, datetime | None] = {}
        date_filter_applied = False

        if day is not None:
            candidates = list(self.session.scalars(ordered.limit(MAX_DATE_CANDIDATES)))
            slots, google_unavailable = self._nearest_slots(candidates, day)
            if google_unavailable:
                log.warning("Google Calendar unavailable during market date search; disabling date filter")
                total, page_orgs = self._paginate(query, ordered, offset, limit)
            else:
                matched = [org for org in candidates if slots.get(org.id) is not None]
                total = len(matched)
                page_orgs = matched[offset : offset + limit]
                nearest_by_org = {org.id: slots[org.id] for org in page_orgs}
                date_filter_applied = True
        else:
            total, page_orgs = self._paginate(query, ordered, offset, limit)
            nearest_by_org, _ = self._nearest_slots(page_orgs, today)

        min_prices = self._min_prices([org.id for org in page_orgs])
        items = [self._to_item(org, min_prices.get(org.id), nearest_by_org.get(org.id)) for org in page_orgs]
        return MarketSearchResult(
            items=items,
            total=total,
            page=page,
            limit=limit,
            has_more=offset + len(items) < total,
            date_filter_applied=date_filter_applied,
        )

    def _paginate(
        self,
        base_query: Select[tuple[Organization]],
        ordered_query: Select[tuple[Organization]],
        offset: int,
        limit: int,
    ) -> tuple[int, list[Organization]]:
        total = self.session.scalar(select(func.count()).select_from(base_query.subquery())) or 0
        if offset >= total:
            return total, []
        page_orgs = list(self.session.scalars(ordered_query.offset(offset).limit(limit)))
        return total, page_orgs

    def _min_prices(self, org_ids: list[int]) -> dict[int, Decimal]:
        if not org_ids:
            return {}
        rows = self.session.execute(
            select(Service.organization_id, func.min(Service.price))
            .where(Service.organization_id.in_(org_ids), Service.is_active.is_(True))
            .group_by(Service.organization_id)
        )
        return {org_id: min_price for org_id, min_price in rows if min_price is not None}

    def _nearest_slots(self, orgs: list[Organization], day: date) -> tuple[dict[int, datetime | None], bool]:
        if not orgs:
            return {}, False
        org_ids = [org.id for org in orgs]
        staff_by_org: dict[int, list[Staff]] = defaultdict(list)
        for member in self.session.scalars(
            select(Staff).where(Staff.organization_id.in_(org_ids), Staff.is_active.is_(True))
        ):
            if member.calendar is not None and any(s.is_active for s in member.services):
                staff_by_org[member.organization_id].append(member)

        days_by_org, google_unavailable = self.calendars.cached_hours_and_busy_many(
            staff_by_org, day, self.occupancy_cache, self.cache_lock
        )
        now = datetime.now(UTC)
        slots: dict[int, datetime | None] = {}
        for org in orgs:
            org_days = days_by_org.get(org.id)
            slots[org.id] = self._earliest_org_slot(staff_by_org[org.id], org_days, now) if org_days else None
        return slots, google_unavailable

    @staticmethod
    def _earliest_org_slot(
        members: list[Staff],
        days: dict[int, tuple[list[Span], list[Span]]],
        earliest: datetime,
    ) -> datetime | None:
        best: datetime | None = None
        for member in members:
            if member.id not in days:
                continue
            active_durations = sorted({s.duration_min for s in member.services if s.is_active})
            if not active_durations:
                continue
            # Shortest active service guarantees finding the earliest possible free slot for this master.
            duration = timedelta(minutes=active_durations[0])
            slots = free_slots([(member.id, *days[member.id])], duration, earliest)
            if slots and (best is None or slots[0].starts_at < best):
                best = slots[0].starts_at
        return best

    @staticmethod
    def _to_item(org: Organization, min_price: Decimal | None, nearest_slot: datetime | None) -> MarketBusinessItem:
        categories = sorted(
            org.organization_categories,
            key=lambda link: (not link.is_primary, link.category.position),
        )
        return MarketBusinessItem(
            id=org.id,
            name=org.name,
            slug=org.slug,
            description=org.description,
            address=org.address,
            city=org.city,
            categories=[
                MarketBusinessCategory(slug=link.category.slug, name=link.category.name, is_primary=link.is_primary)
                for link in categories
            ],
            min_price=min_price,
            rating=None,
            reviews_count=0,
            cover_url=None,
            nearest_slot=nearest_slot,
            is_promoted=False,
            published_at=org.published_at,
        )
