"""AI Result storage: customer subscriptions and the generation queue."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.customer import CustomerRow
from database.models.features import AiGenerationRow, CustomerSubscriptionRow

from .base import BaseSqlRepository

_COLUMNS = (
    "id",
    "customer_id",
    "service_id",
    "prompt",
    "source_storage_key",
    "reference_storage_keys",
    "reference_takes",
    "elements",
    "status",
    "storage_key",
    "error",
    "cost",
    "attempts",
    "created_at",
)


def _gen(r: AiGenerationRow) -> dict:
    return {c: getattr(r, c) for c in _COLUMNS}


class QuotaExceeded(Exception):
    def __init__(self, scope: str) -> None:
        super().__init__(scope)
        self.scope = scope


class SqlAiRepository(BaseSqlRepository):
    # --- subscriptions ------------------------------------------------------
    def upsert_subscription(
        self,
        customer_id: uuid.UUID,
        stripe_subscription_id: str,
        status: str,
        current_period_end: datetime | None,
    ) -> None:
        with self._transaction() as s:
            s.execute(
                pg_insert(CustomerSubscriptionRow)
                .values(
                    id=uuid.uuid4(),
                    customer_id=customer_id,
                    stripe_subscription_id=stripe_subscription_id,
                    status=status,
                    current_period_end=current_period_end,
                )
                .on_conflict_do_update(
                    index_elements=["stripe_subscription_id"],
                    set_={"status": status, "current_period_end": current_period_end},
                )
            )

    def active_subscription(self, customer_id: uuid.UUID) -> dict | None:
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
            return {"status": row.status, "current_period_end": row.current_period_end}

    def customer_stripe(self, customer_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(CustomerRow, customer_id)
            if row is None:
                return None
            return {
                "stripe_customer_id": row.stripe_customer_id,
                "email": row.email,
                "name": f"{row.first_name} {row.last_name}".strip(),
            }

    def set_customer_stripe_id(self, customer_id: uuid.UUID, stripe_id: str) -> str:
        with self._transaction() as s:
            row = s.get(CustomerRow, customer_id, with_for_update=True)
            if row is None:
                return stripe_id
            if row.stripe_customer_id is None:
                row.stripe_customer_id = stripe_id
            return row.stripe_customer_id

    # --- generations ----------------------------------------------------------
    def create_generation(
        self,
        customer_id: uuid.UUID,
        service_id: uuid.UUID | None,
        prompt: str,
        source_storage_key: str | None,
        reference_storage_keys: list[str],
        reference_takes: list[list[str]],
        elements: list[str],
        daily_quota: int,
        monthly_quota: int,
        now: datetime,
    ) -> dict:
        """Insert a queued job unless a quota is used up.

        The customer row is locked for the check + insert, so parallel requests cannot all
        pass the quota check together.
        """
        with self._transaction() as s:
            s.get(CustomerRow, customer_id, with_for_update=True)
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            counted = AiGenerationRow.status != "failed"
            used_month = s.execute(
                select(func.count()).where(
                    AiGenerationRow.customer_id == customer_id,
                    AiGenerationRow.created_at >= month_start,
                    counted,
                )
            ).scalar_one()
            if used_month >= monthly_quota:
                raise QuotaExceeded("monthly")
            used_day = s.execute(
                select(func.count()).where(
                    AiGenerationRow.customer_id == customer_id,
                    AiGenerationRow.created_at >= day_start,
                    counted,
                )
            ).scalar_one()
            if used_day >= daily_quota:
                raise QuotaExceeded("daily")
            row = AiGenerationRow(
                id=uuid.uuid4(),
                customer_id=customer_id,
                service_id=service_id,
                prompt=prompt,
                source_storage_key=source_storage_key,
                reference_storage_keys=reference_storage_keys,
                reference_takes=reference_takes,
                elements=elements,
                status="queued",
            )
            s.add(row)
            s.flush()
            return _gen(row)

    def usage(self, customer_id: uuid.UUID, now: datetime) -> dict[str, int]:
        with self._session() as s:
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

            def count(since: datetime) -> int:
                return s.execute(
                    select(func.count()).where(
                        AiGenerationRow.customer_id == customer_id,
                        AiGenerationRow.created_at >= since,
                        AiGenerationRow.status != "failed",
                    )
                ).scalar_one()

            return {"used_this_month": count(month_start), "used_today": count(day_start)}

    def global_usage(self, since: datetime) -> int:
        """Generations created since ``since`` across all customers (free-allowance budget)."""
        with self._session() as s:
            return s.execute(
                select(func.count()).where(
                    AiGenerationRow.created_at >= since,
                    AiGenerationRow.status != "failed",
                )
            ).scalar_one()

    def get_generation(self, generation_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(AiGenerationRow, generation_id)
            return _gen(row) if row else None

    def claim_queued(self, limit: int, stale_after: timedelta) -> list[dict]:
        """Take queued jobs (and reclaim ones stuck ``running`` after a crash)."""
        cutoff = datetime.now(UTC) - stale_after
        with self._transaction() as s:
            rows = list(
                s.execute(
                    select(AiGenerationRow)
                    .where(
                        (AiGenerationRow.status == "queued")
                        | ((AiGenerationRow.status == "running") & (AiGenerationRow.updated_at < cutoff))
                    )
                    .order_by(AiGenerationRow.created_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                ).scalars()
            )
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
