from typing import Annotated

from fastapi import APIRouter, Path, status

from app.api.deps import CurrentOrg, ReviewsDep
from app.api.schemas import ReviewOut, ReviewReplyIn, ReviewReplyOut
from app.domain.entities import Review

MAX_BIGINT = 2**63 - 1

router = APIRouter(prefix="/reviews")


def _review_out(review: Review) -> ReviewOut:
    return ReviewOut(
        id=review.id,
        rating=review.rating,
        text=review.text,
        status=review.status,  # type: ignore[arg-type]
        author_name=review.client.name if review.client is not None else "Клиент",
        created_at=review.created_at,
        published_at=review.published_at,
        reply=ReviewReplyOut.model_validate(review.reply) if review.reply is not None else None,
    )


@router.get("")
def list_reviews(org: CurrentOrg, reviews: ReviewsDep) -> list[ReviewOut]:
    return [_review_out(review) for review in reviews.list_for_org(org.id)]


@router.post("/{review_id}/reply", status_code=status.HTTP_201_CREATED)
def reply_to_review(
    review_id: Annotated[int, Path(ge=1, le=MAX_BIGINT)],
    body: ReviewReplyIn,
    org: CurrentOrg,
    reviews: ReviewsDep,
) -> ReviewReplyOut:
    reply = reviews.reply(org.id, review_id, body.text)
    return ReviewReplyOut.model_validate(reply)
