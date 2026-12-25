from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.clock import MINSK
from app.domain.dates import day_window
from app.domain.entities import AiSession, Organization
from app.domain.errors import QuotaExhausted

DAILY_VOICE_SECONDS = 60 * 60


class UsageService:
    def __init__(self, session: Session, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.session = session
        self.now = now

    def remaining_seconds(self, org: Organization) -> int:
        """What is left of today's (Minsk) free voice minutes."""
        today, tomorrow = day_window(self.now().astimezone(MINSK).date(), MINSK)
        used = self.session.scalar(
            select(func.sum(AiSession.seconds)).where(
                AiSession.organization_id == org.id,
                AiSession.started_at >= today,
                AiSession.started_at < tomorrow,
            )
        )
        return max(DAILY_VOICE_SECONDS - (used or 0), 0)

    def start(self, org: Organization, channel: str) -> AiSession:
        if self.remaining_seconds(org) <= 0:
            raise QuotaExhausted
        ai_session = AiSession(organization_id=org.id, channel=channel, started_at=self.now())
        self.session.add(ai_session)
        self.session.commit()
        return ai_session

    def finish(self, session_id: int, seconds: int) -> None:
        self.session.get_one(AiSession, session_id).seconds = seconds
        self.session.commit()
