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
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from app.domain.clock import MINSK
from app.domain.errors import DomainError, NotFound


@dataclass(frozen=True)
class MarketCategory:
    slug: str
    name: str


@dataclass(frozen=True)
class MarketCity:
    slug: str
    name: str


@dataclass(frozen=True)
class MarketService:
    id: int
    title: str
    duration_min: int
    price: Decimal


@dataclass(frozen=True)
class MarketStaff:
    id: int
    name: str
    service_ids: tuple[int, ...]


@dataclass(frozen=True)
class MarketBusinessCard:
    slug: str
    name: str
    city: MarketCity
    address: str
    description: str
    cover_photo: str
    categories: tuple[MarketCategory, ...]
    rating: float | None
    reviews_count: int
    min_price: Decimal
    services_preview: tuple[MarketService, ...]
    next_slot_at: datetime | None
    is_promoted: bool
    is_mock: bool = True


@dataclass(frozen=True)
class MarketBusinessDetail:
    slug: str
    name: str
    city: MarketCity
    address: str
    description: str
    cover_photo: str
    photos: tuple[str, ...]
    categories: tuple[MarketCategory, ...]
    rating: float | None
    reviews_count: int
    min_price: Decimal
    services: tuple[MarketService, ...]
    staff: tuple[MarketStaff, ...]
    next_slot_at: datetime | None
    is_promoted: bool
    published_at: datetime
    is_mock: bool = True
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
    items: list[MarketBusinessItem]
    items: list[MarketBusinessCard]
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
        occupancy_cache: MutableMapping[tuple[str, date], list[Span]],
        cache_lock: threading.Lock,
    ) -> None:
        self.session = session
        self.calendars = calendars
        self.occupancy_cache = occupancy_cache
        self.cache_lock = cache_lock
    is_mock: bool = True


@dataclass(frozen=True)
class _MockRecord:
    slug: str
    name: str
    city_slug: str
    address: str
    description: str
    photos: tuple[str, ...]
    category_slugs: tuple[str, ...]
    raw_rating: float | None
    reviews_count: int
    services: tuple[MarketService, ...]
    staff: tuple[MarketStaff, ...]
    published_at: datetime
    slot_time: time
    closed_weekdays: tuple[int, ...] = ()
    promoted_at: datetime | None = None


CATEGORIES: tuple[MarketCategory, ...] = (
    MarketCategory("beauty", "Красота"),
    MarketCategory("health", "Медицина и здоровье"),
    MarketCategory("sport", "Спорт и фитнес"),
    MarketCategory("auto", "Авто"),
    MarketCategory("repair", "Ремонт и строительство"),
    MarketCategory("education", "Образование"),
    MarketCategory("household", "Бытовые услуги"),
    MarketCategory("legal-finance", "Юридические и финансовые услуги"),
    MarketCategory("photo-video", "Фото и видео"),
    MarketCategory("leisure", "Досуг"),
    MarketCategory("pets", "Животные"),
    MarketCategory("other", "Прочее"),
)

CITIES: tuple[MarketCity, ...] = (
    MarketCity("minsk", "Минск"),
    MarketCity("gomel", "Гомель"),
    MarketCity("brest", "Брест"),
    MarketCity("vitebsk", "Витебск"),
    MarketCity("grodno", "Гродно"),
    MarketCity("mogilev", "Могилёв"),
)

CATEGORIES_BY_SLUG = {category.slug: category for category in CATEGORIES}
CITIES_BY_SLUG = {city.slug: city for city in CITIES}

MIN_REVIEWS_FOR_RATING = 3
MAX_DATE_HORIZON_DAYS = 30

_MOCK_RECORDS: tuple[_MockRecord, ...] = (
    _MockRecord(
        slug="salon-len",
        name="Салон «Лён»",
        city_slug="minsk",
        address="г. Минск, пр-т Независимости, 18",
        description=(
            "Стрижки, сложное окрашивание и уход за волосами в центре Минска. "
            "Работаем на профессиональной косметике, запись без предоплаты."
        ),
        photos=("/landing/img/cat-hair.webp", "/landing/img/c-salon.webp"),
        category_slugs=("beauty",),
        raw_rating=4.9,
        reviews_count=42,
        services=(
            MarketService(101, "Женская стрижка", 60, Decimal("55.00")),
            MarketService(102, "Окрашивание в один тон", 120, Decimal("130.00")),
            MarketService(103, "Укладка на брашинг", 45, Decimal("40.00")),
            MarketService(104, "Восстанавливающий уход", 45, Decimal("65.00")),
        ),
        staff=(
            MarketStaff(1, "Анна", (101, 102, 103)),
            MarketStaff(2, "Мария", (101, 103, 104)),
        ),
        published_at=datetime(2026, 10, 15, 10, 0, tzinfo=UTC),
        slot_time=time(11, 30),
        promoted_at=datetime(2026, 11, 1, 9, 0, tzinfo=UTC),
    ),
    _MockRecord(
        slug="barbershop-sever",
        name="Барбершоп «Север»",
        city_slug="minsk",
        address="г. Минск, ул. Октябрьская, 16",
        description=(
            "Мужские стрижки, моделирование бороды и королевское бритьё. "
            "Удобная парковка, кофе и запись на точное время без очередей."
        ),
        photos=("/landing/img/c-barber.webp", "/landing/img/row-master.webp"),
        category_slugs=("beauty",),
        raw_rating=4.8,
        reviews_count=31,
        services=(
            MarketService(201, "Мужская стрижка", 45, Decimal("45.00")),
            MarketService(202, "Стрижка + борода", 75, Decimal("70.00")),
            MarketService(203, "Моделирование бороды", 30, Decimal("30.00")),
        ),
        staff=(
            MarketStaff(3, "Игорь", (201, 202, 203)),
            MarketStaff(4, "Артём", (201, 202)),
        ),
        published_at=datetime(2026, 10, 20, 12, 0, tzinfo=UTC),
        slot_time=time(14, 0),
        closed_weekdays=(0,),
    ),
    _MockRecord(
        slug="nails-atelier",
        name="Студия маникюра «Палитра»",
        city_slug="minsk",
        address="г. Минск, ул. Немига, 5",
        description=(
            "Аппаратный и комбинированный маникюр, укрепление гелем и педикюр. "
            "Стерилизация инструментов по стандартам Минздрава."
        ),
        photos=("/landing/img/cat-nails.webp", "/landing/img/c-salon.webp"),
        category_slugs=("beauty",),
        raw_rating=4.9,
        reviews_count=19,
        services=(
            MarketService(301, "Маникюр с покрытием гель-лак", 90, Decimal("60.00")),
            MarketService(302, "Педикюр полный", 90, Decimal("85.00")),
            MarketService(303, "Снятие и уход", 45, Decimal("30.00")),
        ),
        staff=(
            MarketStaff(5, "Ольга", (301, 302, 303)),
            MarketStaff(6, "Екатерина", (301, 303)),
        ),
        published_at=datetime(2026, 10, 22, 9, 0, tzinfo=UTC),
        slot_time=time(10, 0),
    ),
    _MockRecord(
        slug="brows-mira",
        name="Студия взгляда Mira",
        city_slug="grodno",
        address="г. Гродно, ул. Советская, 14",
        description=(
            "Коррекция и окрашивание бровей, ламинирование ресниц и бережный уход. "
            "Индивидуальный подбор формы и оттенка."
        ),
        photos=("/landing/img/cat-brows.webp",),
        category_slugs=("beauty",),
        raw_rating=4.7,
        reviews_count=11,
        services=(
            MarketService(401, "Коррекция и окрашивание бровей", 45, Decimal("35.00")),
            MarketService(402, "Ламинирование ресниц", 60, Decimal("55.00")),
            MarketService(403, "Комплекс брови + ресницы", 90, Decimal("80.00")),
        ),
        staff=(MarketStaff(7, "Дарья", (401, 402, 403)),),
        published_at=datetime(2026, 10, 25, 11, 0, tzinfo=UTC),
        slot_time=time(12, 30),
        closed_weekdays=(6,),
    ),
    _MockRecord(
        slug="dent-belarus",
        name="Стоматология «БелДент»",
        city_slug="minsk",
        address="г. Минск, ул. Сурганова, 43",
        description=(
            "Терапевтическая и эстетическая стоматология, профессиональная гигиена "
            "и диагностика. Приём по предварительной записи."
        ),
        photos=("/landing/img/cat-dental.webp",),
        category_slugs=("health",),
        raw_rating=4.9,
        reviews_count=27,
        services=(
            MarketService(501, "Консультация стоматолога", 30, Decimal("35.00")),
            MarketService(502, "Профессиональная чистка зубов", 60, Decimal("120.00")),
            MarketService(503, "Лечение кариеса", 60, Decimal("165.00")),
        ),
        staff=(
            MarketStaff(8, "Дмитрий Ковалёв", (501, 502, 503)),
            MarketStaff(9, "Елена Соколова", (501, 502)),
        ),
        published_at=datetime(2026, 10, 18, 8, 30, tzinfo=UTC),
        slot_time=time(9, 30),
        closed_weekdays=(6,),
        promoted_at=datetime(2026, 11, 2, 10, 0, tzinfo=UTC),
    ),
    _MockRecord(
        slug="massage-balans",
        name="Кабинет массажа «Баланс»",
        city_slug="brest",
        address="г. Брест, бульвар Космонавтов, 66",
        description=(
            "Классический, спортивный и расслабляющий массаж спины и всего тела. "
            "Сертифицированные специалисты с медицинским образованием."
        ),
        photos=("/landing/img/cat-massage.webp",),
        category_slugs=("health", "sport"),
        raw_rating=4.8,
        reviews_count=15,
        services=(
            MarketService(601, "Массаж спины", 45, Decimal("45.00")),
            MarketService(602, "Общий массаж тела", 60, Decimal("70.00")),
            MarketService(603, "Спортивный массаж", 60, Decimal("75.00")),
        ),
        staff=(MarketStaff(10, "Алексей", (601, 602, 603)),),
        published_at=datetime(2026, 10, 28, 14, 0, tzinfo=UTC),
        slot_time=time(16, 0),
    ),
    _MockRecord(
        slug="cosmo-skin",
        name="Клиника косметологии SkinLab",
        city_slug="gomel",
        address="г. Гомель, пр-т Ленина, 32",
        description=(
            "Уходовые процедуры, чистка лица, пилинги и консультации дерматолога-косметолога. "
            "Современное оборудование и мягкие протоколы."
        ),
        photos=("/landing/img/cat-skin.webp",),
        category_slugs=("health", "beauty"),
        raw_rating=5.0,
        reviews_count=2,  # < 3 reviews: displays «Новый» instead of rating
        services=(
            MarketService(701, "Комбинированная чистка лица", 75, Decimal("95.00")),
            MarketService(702, "Консультация косметолога", 30, Decimal("30.00")),
            MarketService(703, "Уходовая программа «Сияние»", 60, Decimal("110.00")),
        ),
        staff=(MarketStaff(11, "Наталья", (701, 702, 703)),),
        published_at=datetime(2026, 11, 20, 15, 0, tzinfo=UTC),
        slot_time=time(13, 0),
    ),
    _MockRecord(
        slug="sto-master-auto",
        name="Автосервис «МастерАвто»",
        city_slug="minsk",
        address="г. Минск, ул. Тимирязева, 65Б",
        description=(
            "Компьютерная диагностика, плановое ТО, шиномонтаж и развал-схождение "
            "для легковых автомобилей. Гарантия на все работы."
        ),
        photos=("/landing/img/cat-auto.webp",),
        category_slugs=("auto",),
        raw_rating=4.6,
        reviews_count=24,
        services=(
            MarketService(801, "Компьютерная диагностика", 45, Decimal("50.00")),
            MarketService(802, "Замена масла и фильтров", 60, Decimal("65.00")),
            MarketService(803, "Сезонный шиномонтаж R16-R18", 60, Decimal("85.00")),
        ),
        staff=(
            MarketStaff(12, "Сергей", (801, 802, 803)),
            MarketStaff(13, "Виктор", (802, 803)),
        ),
        published_at=datetime(2026, 10, 12, 7, 0, tzinfo=UTC),
        slot_time=time(10, 30),
        closed_weekdays=(6,),
    ),
    _MockRecord(
        slug="fitness-point",
        name="Студия персональных тренировок Point",
        city_slug="vitebsk",
        address="г. Витебск, пр-т Московский, 21",
        description=(
            "Персональные силовые и функциональные тренировки, пилатес "
            "и восстановление после нагрузок в мини-группах и индивидуально."
        ),
        photos=("/landing/img/row-client.webp",),
        category_slugs=("sport",),
        raw_rating=4.8,
        reviews_count=9,
        services=(
            MarketService(901, "Персональная тренировка", 60, Decimal("40.00")),
            MarketService(902, "Пилатес индивидуально", 60, Decimal("45.00")),
            MarketService(903, "Вводная диагностика и план", 45, Decimal("25.00")),
        ),
        staff=(MarketStaff(14, "Максим", (901, 902, 903)),),
        published_at=datetime(2026, 10, 30, 10, 0, tzinfo=UTC),
        slot_time=time(18, 0),
    ),
    _MockRecord(
        slug="photo-svet",
        name="Фотостудия «Свет»",
        city_slug="minsk",
        address="г. Минск, ул. Куйбышева, 22",
        description=(
            "Портретная, семейная и предметная фотосъёмка, аренда зала "
            "с естественным светом и импульсным оборудованием."
        ),
        photos=("/landing/img/how-search.webp",),
        category_slugs=("photo-video", "leisure"),
        raw_rating=4.9,
        reviews_count=14,
        services=(
            MarketService(1001, "Аренда зала (1 час)", 60, Decimal("75.00")),
            MarketService(1002, "Портретная фотосессия", 90, Decimal("180.00")),
            MarketService(1003, "Экспресс-съёмка для бизнеса", 45, Decimal("110.00")),
        ),
        staff=(MarketStaff(15, "Полина", (1001, 1002, 1003)),),
        published_at=datetime(2026, 11, 5, 13, 0, tzinfo=UTC),
        slot_time=time(15, 0),
    ),
    _MockRecord(
        slug="vet-lapa",
        name="Груминг и веткабинет «Лапа»",
        city_slug="mogilev",
        address="г. Могилёв, ул. Первомайская, 42",
        description=(
            "Бережный груминг собак и кошек, гигиенический уход, стрижка когтей и профилактический осмотр ветеринара."
        ),
        photos=("/landing/img/how-master.webp",),
        category_slugs=("pets",),
        raw_rating=None,
        reviews_count=1,  # < 3 reviews: displays «Новый»
        services=(
            MarketService(1101, "Комплексный груминг (малые породы)", 90, Decimal("65.00")),
            MarketService(1102, "Экспресс-линька кошек", 60, Decimal("50.00")),
            MarketService(1103, "Осмотр ветеринара", 30, Decimal("30.00")),
        ),
        staff=(MarketStaff(16, "Татьяна", (1101, 1102, 1103)),),
        published_at=datetime(2026, 11, 25, 10, 0, tzinfo=UTC),
        slot_time=time(11, 0),
    ),
    _MockRecord(
        slug="pravo-consult",
        name="Центр консультаций «Право и Учёт»",
        city_slug="minsk",
        address="г. Минск, ул. Интернациональная, 11",
        description=(
            "Юридические и бухгалтерские консультации для малого бизнеса и ИП "
            "в Беларуси: договоры, налоги, регистрация и аудит."
        ),
        photos=("/landing/img/b-desk.webp",),
        category_slugs=("legal-finance", "education"),
        raw_rating=4.7,
        reviews_count=8,
        services=(
            MarketService(1201, "Консультация юриста", 60, Decimal("90.00")),
            MarketService(1202, "Проверка договора", 45, Decimal("70.00")),
            MarketService(1203, "Консультация по налогам ИП", 60, Decimal("80.00")),
        ),
        staff=(MarketStaff(17, "Андрей", (1201, 1202, 1203)),),
        published_at=datetime(2026, 11, 10, 9, 0, tzinfo=UTC),
        slot_time=time(10, 0),
        closed_weekdays=(5, 6),
    ),
)

_RECORDS_BY_SLUG = {record.slug: record for record in _MOCK_RECORDS}


def _minsk_now(now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(MINSK)


def _public_rating(record: _MockRecord) -> float | None:
    if record.reviews_count < MIN_REVIEWS_FOR_RATING or record.raw_rating is None:
        return None
    return round(record.raw_rating, 1)


def _is_promoted_for(record: _MockRecord, category: str | None) -> bool:
    return record.promoted_at is not None and (category is None or record.category_slugs[0] == category)


def _next_slot_for(record: _MockRecord, target_day: date | None, now_minsk: datetime) -> datetime | None:
    if target_day is not None:
        if target_day.weekday() in record.closed_weekdays:
            return None
        slot = datetime.combine(target_day, record.slot_time, tzinfo=MINSK)
        if target_day == now_minsk.date() and slot <= now_minsk:
            return None
        return slot.astimezone(UTC)

    candidate = now_minsk.date() + timedelta(days=1)
    for _ in range(7):
        if candidate.weekday() not in record.closed_weekdays:
            return datetime.combine(candidate, record.slot_time, tzinfo=MINSK).astimezone(UTC)
        candidate += timedelta(days=1)
    return None


def _matches_query(record: _MockRecord, query: str) -> bool:
    needle = query.casefold()
    if needle in record.name.casefold() or needle in record.description.casefold():
        return True
    if any(needle in service.title.casefold() for service in record.services):
        return True
    return any(needle in CATEGORIES_BY_SLUG[slug].name.casefold() for slug in record.category_slugs)


def _to_card(
    record: _MockRecord, target_day: date | None, category: str | None, now_minsk: datetime
) -> MarketBusinessCard:
    return MarketBusinessCard(
        slug=record.slug,
        name=record.name,
        city=CITIES_BY_SLUG[record.city_slug],
        address=record.address,
        description=record.description,
        cover_photo=record.photos[0],
        categories=tuple(CATEGORIES_BY_SLUG[slug] for slug in record.category_slugs),
        rating=_public_rating(record),
        reviews_count=record.reviews_count,
        min_price=min(service.price for service in record.services),
        services_preview=record.services[:3],
        next_slot_at=_next_slot_for(record, target_day, now_minsk),
        is_promoted=_is_promoted_for(record, category),
    )


def _to_detail(record: _MockRecord, now_minsk: datetime) -> MarketBusinessDetail:
    return MarketBusinessDetail(
        slug=record.slug,
        name=record.name,
        city=CITIES_BY_SLUG[record.city_slug],
        address=record.address,
        description=record.description,
        cover_photo=record.photos[0],
        photos=record.photos,
        categories=tuple(CATEGORIES_BY_SLUG[slug] for slug in record.category_slugs),
        rating=_public_rating(record),
        reviews_count=record.reviews_count,
        min_price=min(service.price for service in record.services),
        services=record.services,
        staff=record.staff,
        next_slot_at=_next_slot_for(record, None, now_minsk),
        is_promoted=record.promoted_at is not None,
        published_at=record.published_at,
    )


class MockMarketService:
    """In-memory mock marketplace catalog matching OnTime TZ §4.2.5 and §4.2.20."""

    def categories(self) -> tuple[MarketCategory, ...]:
        return CATEGORIES

    def cities(self) -> tuple[MarketCity, ...]:
        return CITIES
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
        now: datetime | None = None,
    ) -> MarketSearchResult:
        now_minsk = _minsk_now(now)
        current_day = now_minsk.date()

        if city is not None and city not in CITIES_BY_SLUG:
            raise DomainError("Неизвестный город")
        if category is not None and category not in CATEGORIES_BY_SLUG:
            raise DomainError("Неизвестная категория")
        if day is not None and (day < current_day or day > current_day + timedelta(days=MAX_DATE_HORIZON_DAYS)):
            raise DomainError("Дата должна быть в пределах 30 дней от сегодня")

        cleaned_q = q.strip() if q else ""

        matched = [
            record
            for record in _MOCK_RECORDS
            if (city is None or record.city_slug == city)
            and (category is None or category in record.category_slugs)
            and (not cleaned_q or _matches_query(record, cleaned_q))
            and (day is None or _next_slot_for(record, day, now_minsk) is not None)
        ]

        def sort_key(record: _MockRecord) -> tuple[int, float, int, float, float]:
            is_promoted_here = _is_promoted_for(record, category)
            rating = _public_rating(record)
            return (
                0 if is_promoted_here else 1,
                record.promoted_at.timestamp() if is_promoted_here and record.promoted_at else 0.0,
                0 if rating is not None else 1,
                -(rating or 0.0),
                -record.published_at.timestamp(),
            )

        matched.sort(key=sort_key)
        total = len(matched)
        start = (page - 1) * limit
        page_records = matched[start : start + limit]
        items = [_to_card(record, day, category, now_minsk) for record in page_records]

        return MarketSearchResult(
            items=items,
            total=total,
            page=page,
            limit=limit,
            has_more=start + len(items) < total,
            date_filter_applied=True,
        )

    def business(self, slug: str, *, now: datetime | None = None) -> MarketBusinessDetail:
        record = _RECORDS_BY_SLUG.get(slug)
        if record is None:
            raise NotFound("Бизнес не найден")
        return _to_detail(record, _minsk_now(now))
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
