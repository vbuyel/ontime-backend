"""Organization ORM mapped model."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


class OrganizationRow(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint(
            "slot_step_minutes IN (5, 10, 15, 20, 30, 60)", name="ck_organizations_slot_step"
        ),
        CheckConstraint("min_lead_minutes >= 0", name="ck_organizations_min_lead"),
        CheckConstraint(
            "legal_form IN ('individual', 'legal_entity')", name="ck_organizations_legal_form"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    timezone: Mapped[str] = mapped_column(String(100), nullable=False)
    slot_step_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=15, server_default=text("15")
    )
    min_lead_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    address: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Legal details, required at registration; NULL only for organizations created earlier.
    legal_form: Mapped[str | None] = mapped_column(String(20), nullable=True)
    unp: Mapped[str | None] = mapped_column(String(9), nullable=True)
    legal_address: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    registration_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Stripe Connect (5.2): the business's connected account.
    stripe_account_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_charges_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    stripe_payouts_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Soft delete (A.7): the row is archived, never removed — financial records keep
    # pointing at it.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=func.now()
    )
