import logging
import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from cachetools import TTLCache
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.domain.clock import MINSK
from app.domain.entities import Category, City, Organization, OrganizationCategory, Service, Staff
from app.domain.errors import CalendarUnavailable, DomainError
from app.domain.ports import Span
from app.domain.services.booking import free_slots
from app.domain.services.calendar_sync import CalendarSyncService

log = logging.getLogger(__name__)

MAX_DATE_HORIZON_DAYS = 30
MAX_DATE_CANDIDATES = 50
MAX_CALENDARS_PER_BATCH = 50
BUSY_CACHE_TTL_SECONDS = 60


class BusyCache:
    """Thread-safe in-memory TTL cache for master (working hours, busy time) keyed by (calendar_id, day)."""

    def __init__(self, maxsize: int = 2048, ttl: int = BUSY_CACHE_TTL_SECONDS) -> None:
        self._cache: TTLCache[tuple[str, date], tuple[list[Span], list[Span]]] = TTLCache(maxsize=maxsize, ttl=ttl)
        self._lock = threading.Lock()

    def get(self, calendar_id: str, day: date) -> tuple[list[Span], list[Span]] | None:
        with self._lock:
            return self._cache.get((calendar_id, day))

    def set(self, calendar_id: str, day: date, value: tuple[list[Span], list[Span]]) -> None:
        with self._lock:
            self._cache[(calendar_id, day)] = value

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()


@dataclass(frozen=True)
class MarketBusiness:
    org: Organization
    categories: list[OrganizationCategory]
    min_price: Decimal | None
    services_count: int
    nearest_slot: datetime | None


@dataclass(frozen=True)
class MarketSearchResult:
    items: list[MarketBusiness]
    total: int
    page: int
    limit: int
    date_filter_applied: bool

    @property
    def has_more(self) -> bool:
        return self.page * self.limit < self.total


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class MarketService:
    """Public business catalog: dictionaries and search with optional date availability filtering."""

    def __init__(self, session: Session, calendars: CalendarSyncService, busy_cache: BusyCache) -> None:
        self.session = session
        self.calendars = calendars
        self.busy_cache = busy_cache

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
        now: datetime | None = None,
    ) -> MarketSearchResult:
        current_utc = now or datetime.now(UTC)
        today = current_utc.astimezone(MINSK).date()

        city_entity = self._resolve_city(city) if city is not None else None
        category_entity = self._resolve_category(category) if category is not None else None
        if day is not None and not (today <= day <= today + timedelta(days=MAX_DATE_HORIZON_DAYS)):
            raise DomainError("Дата должна быть в пределах 30 дней от сегодня")

        query = self._base_query(q=q, city=city_entity, category=category_entity)
        offset = (page - 1) * limit

        if day is not None:
            result = self._search_with_date(query, day, page, limit, offset, current_utc)
            if result is not None:
                return result
            # Google Calendar unavailable: gracefully disable the date filter and return DB-only results.
            return self._search_without_date(query, today, page, limit, offset, current_utc, date_filter_applied=False)

        return self._search_without_date(query, today, page, limit, offset, current_utc, date_filter_applied=True)

    def _resolve_city(self, slug: str) -> City:
        found = self.session.scalar(select(City).filter_by(slug=slug))
        if found is None:
            raise DomainError("Город не найден")
        return found

    def _resolve_category(self, slug: str) -> Category:
        found = self.session.scalar(select(Category).filter_by(slug=slug))
        if found is None:
            raise DomainError("Категория не найдена")
        return found

    def _base_query(
        self, *, q: str | None, city: City | None, category: Category | None
    ) -> Select[tuple[Organization]]:
        query = select(Organization).where(Organization.status == "published", Organization.blocked_at.is_(None))
        if city is not None:
            query = query.where(Organization.city_id == city.id)
        if category is not None:
            query = query.where(Organization.category_links.any(OrganizationCategory.category_id == category.id))
        if q is not None and (term := q.strip()):
            pattern = f"%{_escape_like(term)}%"
            query = query.where(
                or_(
                    Organization.name.ilike(pattern, escape="\\"),
                    Organization.services.any(
                        and_(Service.is_active.is_(True), Service.title.ilike(pattern, escape="\\"))
                    ),
                    Organization.category_links.any(
                        OrganizationCategory.category.has(Category.name.ilike(pattern, escape="\\"))
                    ),
                )
            )
        return query.order_by(Organization.published_at.desc().nullslast(), Organization.id.desc())

    def _with_relations(self, query: Select[tuple[Organization]]) -> Select[tuple[Organization]]:
        return query.options(
            joinedload(Organization.city),
            selectinload(Organization.category_links).joinedload(OrganizationCategory.category),
            selectinload(Organization.services),
            selectinload(Organization.staff),
        )

    def _search_without_date(
        self,
        query: Select[tuple[Organization]],
        slot_day: date,
        page: int,
        limit: int,
        offset: int,
        now: datetime,
        *,
        date_filter_applied: bool,
    ) -> MarketSearchResult:
        total = self.session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
        orgs = list(self.session.scalars(self._with_relations(query).offset(offset).limit(limit)))
        calendar_available = date_filter_applied
        items: list[MarketBusiness] = []
        for org in orgs:
            slot: datetime | None = None
            if calendar_available:
                try:
                    slot = self._nearest_slot(org, slot_day, now)
                except CalendarUnavailable:
                    log.warning("Google Calendar unavailable during catalog search; skipping nearest_slot")
                    calendar_available = False
                except DomainError:
                    slot = None
            items.append(self._to_item(org, slot))
        return MarketSearchResult(
            items=items, total=total, page=page, limit=limit, date_filter_applied=date_filter_applied
        )

    def _search_with_date(
        self,
        query: Select[tuple[Organization]],
        day: date,
        page: int,
        limit: int,
        offset: int,
        now: datetime,
    ) -> MarketSearchResult | None:
        candidates = list(self.session.scalars(self._with_relations(query).limit(MAX_DATE_CANDIDATES)))
        matched: list[tuple[Organization, datetime]] = []
        for org in candidates:
            try:
                slot = self._nearest_slot(org, day, now)
            except CalendarUnavailable:
                log.warning("Google Calendar unavailable during catalog date search; disabling date filter")
                return None
            except DomainError:
                slot = None
            if slot is not None:
                matched.append((org, slot))
        page_slice = matched[offset : offset + limit]
        items = [self._to_item(org, slot) for org, slot in page_slice]
        return MarketSearchResult(items=items, total=len(matched), page=page, limit=limit, date_filter_applied=True)

    def _nearest_slot(self, org: Organization, day: date, now: datetime) -> datetime | None:
        active_services = {service.id: service for service in org.services if service.is_active}
        if not active_services:
            return None
        active_staff = [
            member
            for member in org.staff
            if member.is_active
            and member.calendar is not None
            and any(service.id in active_services for service in member.services)
        ]
        if not active_staff:
            return None

        days = self._cached_hours_and_busy(org.id, active_staff, day)
        if not days:
            return None

        earliest: datetime | None = None
        for service in active_services.values():
            performers = [
                member.id
                for member in active_staff
                if member.id in days and any(s.id == service.id for s in member.services)
            ]
            if not performers:
                continue
            slots = free_slots(
                ((staff_id, *days[staff_id]) for staff_id in performers),
                timedelta(minutes=service.duration_min),
                now,
            )
            if slots and (earliest is None or slots[0].starts_at < earliest):
                earliest = slots[0].starts_at
        return earliest

    def _cached_hours_and_busy(
        self, org_id: int, staff: list[Staff], day: date
    ) -> dict[int, tuple[list[Span], list[Span]]]:
        result: dict[int, tuple[list[Span], list[Span]]] = {}
        missing: list[Staff] = []
        for member in staff:
            assert member.calendar is not None
            cached = self.busy_cache.get(member.calendar.google_calendar_id, day)
            if cached is not None:
                result[member.id] = cached
            else:
                missing.append(member)

        if missing:
            start = datetime.combine(day, time(), MINSK)
            end = start + timedelta(days=1)
            # Each master has 2 calendars (hours + records); cap batch at MAX_CALENDARS_PER_BATCH calendars.
            batch_size = MAX_CALENDARS_PER_BATCH // 2
            for index in range(0, len(missing), batch_size):
                chunk = missing[index : index + batch_size]
                fetched = self.calendars.hours_and_busy(org_id, chunk, start, end)
                for member in chunk:
                    if member.id in fetched and member.calendar is not None:
                        self.busy_cache.set(member.calendar.google_calendar_id, day, fetched[member.id])
                        result[member.id] = fetched[member.id]
        return result

    def _to_item(self, org: Organization, nearest_slot: datetime | None) -> MarketBusiness:
        active_services = [service for service in org.services if service.is_active]
        min_price = min((service.price for service in active_services), default=None)
        sorted_categories = sorted(org.category_links, key=lambda link: (not link.is_primary, link.category.position))
        return MarketBusiness(
            org=org,
            categories=sorted_categories,
            min_price=min_price,
            services_count=len(active_services),
            nearest_slot=nearest_slot,
        )
