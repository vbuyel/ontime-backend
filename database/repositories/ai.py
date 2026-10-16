"""AI Result storage: customer subscriptions and the generation queue."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from database.models.customer import CustomerRow
from database.models.features import AiGenerationRow, CustomerSubscriptionRow
from services.ai.quota import QuotaExceeded
from services.ai.records import (
    AiCustomerRecord,
    AiSubscriptionRecord,
    AiUsageRecord,
    GenerationQuota,
    GenerationRecord,
    NewGeneration,
)
from services.ai.repository import AbstractAiRepository

from .base import BaseSqlRepository, to_record


def _gen(r: AiGenerationRow) -> GenerationRecord:
    return to_record(GenerationRecord, r)


class SqlAiRepository(BaseSqlRepository, AbstractAiRepository):
    # --- subscriptions ------------------------------------------------------
    def upsert_subscription(
        self,
        customer_id: uuid.UUID,
        stripe_subscription_id: str,
        status: str,
        current_period_end: datetime | None,
    ) -> None:
        state = {"status": status, "current_period_end": current_period_end}
        insert = pg_insert(CustomerSubscriptionRow).values(
            id=uuid.uuid4(),
            customer_id=customer_id,
            stripe_subscription_id=stripe_subscription_id,
            **state,
        )
        with self._transaction() as s:
            s.execute(
                insert.on_conflict_do_update(index_elements=["stripe_subscription_id"], set_=state)
            )

    def active_subscription(self, customer_id: uuid.UUID) -> AiSubscriptionRecord | None:
        with self._session() as s:
            row = s.execute(
                select(CustomerSubscriptionRow)
                .where(
                    CustomerSubscriptionRow.customer_id == customer_id,
                    CustomerSubscriptionRow.status.in_(("active", "trialing")),
                )
                .order_by(CustomerSubscriptionRow.created_at.desc())
                .limit(1)
            ).scalar_one_or_none()
            if row is None:
                return None
            return AiSubscriptionRecord(
                status=row.status, current_period_end=row.current_period_end
            )

    def customer_stripe(self, customer_id: uuid.UUID) -> AiCustomerRecord | None:
        with self._session() as s:
            row = s.get(CustomerRow, customer_id)
            if row is None:
                return None
            return AiCustomerRecord(
                stripe_customer_id=row.stripe_customer_id,
                email=row.email,
                name=f"{row.first_name} {row.last_name}".strip(),
            )

    def set_customer_stripe_id(self, customer_id: uuid.UUID, stripe_id: str) -> str:
        with self._transaction() as s:
            row = s.get(CustomerRow, customer_id, with_for_update=True)
            if row is None:
                return stripe_id
            if row.stripe_customer_id is None:
                row.stripe_customer_id = stripe_id
            return row.stripe_customer_id

    # --- generations ----------------------------------------------------------
    def create_generation(self, new: NewGeneration, quota: GenerationQuota) -> GenerationRecord:
        """Insert a queued job unless a quota is used up.

        The customer row is locked for the check + insert, so parallel requests cannot all
        pass the quota check together.
        """
        with self._transaction() as s:
            s.get(CustomerRow, new.customer_id, with_for_update=True)
            if _used_since(s, new.customer_id, _month_start(quota.now)) >= quota.monthly:
                raise QuotaExceeded("monthly")
            if _used_since(s, new.customer_id, _day_start(quota.now)) >= quota.daily:
                raise QuotaExceeded("daily")
            row = AiGenerationRow(id=uuid.uuid4(), status="queued", **dataclasses.asdict(new))
            s.add(row)
            s.flush()
            return _gen(row)

    def usage(self, customer_id: uuid.UUID, now: datetime) -> AiUsageRecord:
        with self._session() as s:
            return AiUsageRecord(
                used_this_month=_used_since(s, customer_id, _month_start(now)),
                used_today=_used_since(s, customer_id, _day_start(now)),
            )

    def global_usage(self, since: datetime) -> int:
        """Generations created since ``since`` across all customers (free-allowance budget)."""
        with self._session() as s:
            return s.execute(
                select(func.count()).where(
                    AiGenerationRow.created_at >= since,
                    AiGenerationRow.status != "failed",
                )
            ).scalar_one()

    def get_generation(self, generation_id: uuid.UUID) -> GenerationRecord | None:
        with self._session() as s:
            row = s.get(AiGenerationRow, generation_id)
            return _gen(row) if row else None

    def claim_queued(self, limit: int, stale_after: timedelta) -> list[GenerationRecord]:
        """Take queued jobs (and reclaim ones stuck ``running`` after a crash)."""
        cutoff = datetime.now(UTC) - stale_after
        stuck = (AiGenerationRow.status == "running") & (AiGenerationRow.updated_at < cutoff)
        due = (
            select(AiGenerationRow)
            .where((AiGenerationRow.status == "queued") | stuck)
            .order_by(AiGenerationRow.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        with self._transaction() as s:
            rows = list(s.execute(due).scalars())
            for row in rows:
                row.status = "running"
                row.attempts += 1
            s.flush()
            return [_gen(r) for r in rows]

    def finish(
        self,
        generation_id: uuid.UUID,
        *,
        status: str,
        storage_key: str | None = None,
        error: str | None = None,
        cost: Decimal = Decimal("0"),
    ) -> None:
        with self._transaction() as s:
            row = s.get(AiGenerationRow, generation_id, with_for_update=True)
            if row is None:
                return
            row.status = status
            row.storage_key = storage_key
            row.error = error
            row.cost = cost
            if status == "queued":
                row.storage_key = None


def _month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _used_since(s: Session, customer_id: uuid.UUID, since: datetime) -> int:
    """Generations of the customer since *since*; failed ones do not count."""
    used: int = s.execute(
        select(func.count()).where(
            AiGenerationRow.customer_id == customer_id,
            AiGenerationRow.created_at >= since,
            AiGenerationRow.status != "failed",
        )
    ).scalar_one()
    return used
