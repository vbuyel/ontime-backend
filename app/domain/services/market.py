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


@dataclass(frozen=True)
class MarketSearchResult:
    items: list[MarketBusinessCard]
    total: int
    page: int
    limit: int
    has_more: bool
    date_filter_applied: bool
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
