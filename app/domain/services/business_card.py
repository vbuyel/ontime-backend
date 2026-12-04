from dataclasses import dataclass
from datetime import datetime
from math import ceil

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.domain.entities import (
    Category,
    City,
    Organization,
    OrganizationCategory,
    Photo,
    Review,
    ReviewReply,
    Service,
    Staff,
)
from app.domain.errors import NotFound

MIN_REVIEWS_FOR_RATING = 3
MAX_CARD_PHOTOS = 10


@dataclass(frozen=True)
class CardCategory:
    id: int
    name: str
    slug: str
    is_primary: bool


@dataclass(frozen=True)
class CardStaff:
    id: int
    name: str
    service_ids: list[int]


@dataclass(frozen=True)
class BusinessCard:
    org: Organization
    city: City | None
    categories: list[CardCategory]
    photos: list[Photo]
    services: list[Service]
    staff: list[CardStaff]
    rating: float | None
    reviews_count: int


@dataclass(frozen=True)
class ReviewItem:
    id: int
    rating: int
    text: str
    author_name: str
    created_at: datetime
    published_at: datetime | None
    reply: ReviewReply | None


@dataclass(frozen=True)
class ReviewsPage:
    items: list[ReviewItem]
    total: int
    page: int
    limit: int
    pages: int


class BusinessCardService:
    """Assembles the public business card (`/b/:slug`) and its published reviews."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_card(self, org: Organization) -> BusinessCard:
        city = self.session.get(City, org.city_id) if org.city_id is not None else None

        cat_rows = self.session.execute(
            select(Category, OrganizationCategory.is_primary)
            .join(OrganizationCategory, OrganizationCategory.category_id == Category.id)
            .where(OrganizationCategory.organization_id == org.id)
            .order_by(OrganizationCategory.is_primary.desc(), Category.position.asc())
        ).all()
        categories = [
            CardCategory(id=cat.id, name=cat.name, slug=cat.slug, is_primary=is_primary) for cat, is_primary in cat_rows
        ]

        photos = list(
            self.session.scalars(
                select(Photo)
                .where(Photo.organization_id == org.id)
                .order_by(Photo.position.asc())
                .limit(MAX_CARD_PHOTOS)
            )
        )

        services = list(
            self.session.scalars(
                select(Service).where(Service.organization_id == org.id, Service.is_active).order_by(Service.id.asc())
            )
        )
        active_service_ids = {service.id for service in services}

        staff_rows = list(
            self.session.scalars(
                select(Staff)
                .where(Staff.organization_id == org.id, Staff.is_active)
                .order_by(Staff.id.asc())
            )
        )
        staff: list[CardStaff] = []
        for member in staff_rows:
            member_services = [service.id for service in member.services if service.id in active_service_ids]
            if member_services:
                staff.append(CardStaff(id=member.id, name=member.name, service_ids=member_services))

        reviews_count, avg_rating = self.session.execute(
            select(func.count(Review.id), func.avg(Review.rating)).where(
                Review.organization_id == org.id, Review.status == "published"
            )
        ).one()
        rating = (
            round(float(avg_rating), 1)
            if reviews_count >= MIN_REVIEWS_FOR_RATING and avg_rating is not None
            else None
        )

        return BusinessCard(
            org=org,
            city=city,
            categories=categories,
            photos=photos,
            services=services,
            staff=staff,
            rating=rating,
            reviews_count=reviews_count,
        )

    def list_reviews(self, org: Organization, page: int = 1, limit: int = 10) -> ReviewsPage:
        base = select(Review).where(Review.organization_id == org.id, Review.status == "published")
        total = self.session.scalar(select(func.count()).select_from(base.subquery())) or 0
        pages = ceil(total / limit) if total else 0
        rows = list(
            self.session.scalars(
                base.options(selectinload(Review.client), selectinload(Review.reply))
                .order_by(Review.published_at.desc().nullslast(), Review.id.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        items = [
            ReviewItem(
                id=review.id,
                rating=review.rating,
                text=review.text,
                author_name=review.client.name if review.client is not None else "Клиент",
                created_at=review.created_at,
                published_at=review.published_at,
                reply=review.reply,
            )
            for review in rows
        ]
        return ReviewsPage(items=items, total=total, page=page, limit=limit, pages=pages)

    def get_photo(self, org: Organization, photo_id: int) -> Photo:
        photo = self.session.get(Photo, photo_id)
        if photo is None or photo.organization_id != org.id:
            raise NotFound("Фото не найдено")
        return photo
