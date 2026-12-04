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
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            if isinstance(error.orig, UniqueViolation):
                raise Conflict("Ответ на этот отзыв уже опубликован") from error
            raise
        return reply
