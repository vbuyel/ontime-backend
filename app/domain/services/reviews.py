from psycopg.errors import UniqueViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.domain.entities import Review, ReviewReply
from app.domain.errors import Conflict, DomainError, NotFound

MAX_REPLY_LENGTH = 1000


class ReviewService:
    """Organization reviews and immediate owner replies."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_org(self, org_id: int) -> list[Review]:
        """All reviews of the organization (every status), newest first."""
        query = (
            select(Review)
            .filter_by(organization_id=org_id)
            .options(selectinload(Review.client), selectinload(Review.reply))
            .order_by(Review.created_at.desc(), Review.id.desc())
        )
        return list(self.session.scalars(query))

    def reply(self, org_id: int, review_id: int, text: str) -> ReviewReply:
        """Publishes the single owner reply to a published review without moderation."""
        body = text.strip()
        if "\x00" in body or not 1 <= len(body) <= MAX_REPLY_LENGTH:
            raise DomainError("Текст ответа должен содержать от 1 до 1000 символов")

        review = self.session.get(Review, review_id, with_for_update=True)
        if review is None or review.organization_id != org_id:
            raise NotFound("Отзыв не найден")
        if review.status != "published":
            raise Conflict("Ответить можно только на опубликованный отзыв")
        if review.reply is not None:
            raise Conflict("Ответ на этот отзыв уже опубликован")

        reply = ReviewReply(review=review, text=body)
        self.session.add(reply)
        try:
            self.session.flush()
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from psycopg.errors import UniqueViolation
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.domain.entities import Organization, Review
from app.domain.errors import Conflict, DomainError, NotFound
from app.domain.services.booking import BookingService

REVIEW_WINDOW = timedelta(days=30)
EDIT_WINDOW = timedelta(hours=24)
MIN_RATING_REVIEWS = 3
PAGE_SIZE = 10


@dataclass(frozen=True)
class PublicReviewsPage:
    total: int
    average_rating: float | None
    page: int
    page_size: int
    items: list[Review]


class ReviewService:
    """Client reviews linked to a confirmed completed visit (TZ 4.2.6.3, D32, D60)."""

    def __init__(self, session: Session, bookings: BookingService) -> None:
        self.session = session
        self.bookings = bookings

    def create(self, token: str, rating: int, text: str, now: datetime | None = None) -> Review:
        now = now or datetime.now(UTC)
        booking = self.bookings.get(token)
        record = booking.record

        if record.confirmed_at is None:
            raise Conflict("Отзыв можно оставить только после подтверждённого визита")
        if record.ends_at > now:
            raise Conflict("Отзыв можно оставить только после окончания визита")
        if now - record.ends_at > REVIEW_WINDOW:
            raise Conflict("Срок для оставления отзыва истёк")

        existing = self.session.scalar(select(Review.id).where(Review.record_id == record.id))
        if existing is not None:
            raise Conflict("Отзыв на эту запись уже оставлен")

        recent = self.session.scalar(
            select(Review.id).where(
                Review.organization_id == booking.org.id,
                Review.client_id == record.client_id,
                Review.created_at >= now - REVIEW_WINDOW,
            )
        )
        if recent is not None:
            raise Conflict("Можно оставить не более одного отзыва на один бизнес за 30 дней")

        review = Review(
            organization_id=booking.org.id,
            record_id=record.id,
            client_id=record.client_id,
            rating=rating,
            text=text.strip(),
            status="pending",
        )
        self.session.add(review)
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            if isinstance(error.orig, UniqueViolation):
                raise Conflict("Ответ на этот отзыв уже опубликован") from error
            raise
        return reply
                raise Conflict("Отзыв на эту запись уже оставлен") from None
            raise
        self.session.refresh(review)
        return review

    def get_by_token(self, token: str) -> Review:
        booking = self.bookings.get(token)
        review = self.session.scalar(select(Review).where(Review.record_id == booking.record.id))
        if review is None:
            raise NotFound("Отзыв не найден")
        return review

    def update(
        self, token: str, *, rating: int | None = None, text: str | None = None, now: datetime | None = None
    ) -> Review:
        if rating is None and text is None:
            raise DomainError("Укажите оценку или текст отзыва")
        now = now or datetime.now(UTC)
        review = self.get_by_token(token)
        if review.status != "pending":
            raise Conflict("Отзыв уже прошёл модерацию и недоступен для редактирования")
        if now - review.created_at > EDIT_WINDOW:
            raise Conflict("Редактировать отзыв можно только в течение 24 часов после отправки")

        if rating is not None:
            review.rating = rating
        if text is not None:
            review.text = text.strip()
        self.session.commit()
        self.session.refresh(review)
        return review

    @staticmethod
    def can_edit(review: Review, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        return review.status == "pending" and (now - review.created_at) <= EDIT_WINDOW

    def public_list(self, org: Organization, page: int = 1) -> PublicReviewsPage:
        published_filter = (Review.organization_id == org.id, Review.status == "published")
        total, avg_rating = self.session.execute(
            select(func.count(Review.id), func.avg(Review.rating)).where(*published_filter)
        ).one()
        average = round(float(avg_rating), 1) if total >= MIN_RATING_REVIEWS and avg_rating is not None else None

        items = list(
            self.session.scalars(
                select(Review)
                .options(selectinload(Review.client))
                .where(*published_filter)
                .order_by(Review.published_at.desc().nulls_last(), Review.id.desc())
                .offset((page - 1) * PAGE_SIZE)
                .limit(PAGE_SIZE)
            )
        )
        return PublicReviewsPage(total=total, average_rating=average, page=page, page_size=PAGE_SIZE, items=items)
