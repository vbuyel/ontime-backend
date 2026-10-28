from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domain.entities import Client, Organization, Record, Staff
from app.domain.services.analytics import AnalyticsService
from tests.conftest import Salon

NOON = datetime(2030, 1, 15, 9, tzinfo=UTC)  # Tuesday, 12:00 in Minsk
HOUR = timedelta(hours=1)


def test_records_revenue_new_clients_and_load_per_period(session: Session, salon: Salon) -> None:
    org_id = salon.master.organization_id
    for day in (0, 1):  # 10:00–18:00 in Minsk on Tuesday and Wednesday
        opens = NOON - 2 * HOUR + timedelta(days=day)
        salon.work(opens, opens + 8 * HOUR)
    new = Client(organization_id=org_id, phone="+375291112233", name="Анна", created_at=NOON)
    old = Client(organization_id=org_id, phone="+375291112234", name="Иван", created_at=NOON - timedelta(days=60))
    for client, starts_at in ((new, NOON), (old, NOON + timedelta(days=1)), (new, NOON + timedelta(days=6))):
        session.add(
            Record(
                staff=salon.master, service=salon.service, client=client, starts_at=starts_at, ends_at=starts_at + HOUR
            )
        )
    session.add_all(
        [Staff(organization_id=org_id, name="Ольга"), Staff(organization_id=org_id, name="Ушла", is_active=False)]
    )
    session.flush()
    analytics = AnalyticsService(session, salon.sync, lambda: NOON)
    org = session.get_one(Organization, org_id)

    day = analytics.summary(org, "day")
    assert (day.records, day.revenue, day.new_clients, day.load) == (1, Decimal(45), 1, 12)  # 60 of 480 min
    assert [(m.name, m.records, m.booked_min, m.working_min, m.load) for m in day.staff] == [
        ("Оксана", 1, 60, 480, 12),
        ("Ольга", 0, 0, None, None),  # no Google calendar: hours unknown, left out of the total
    ]

    week = analytics.summary(org, "week")
    assert week.starts_at == datetime(2030, 1, 13, 21, tzinfo=UTC)  # Monday 00:00 in Minsk
    assert (week.records, week.revenue, week.load) == (2, Decimal(90), 12)  # 120 of 960 min

    month = analytics.summary(org, "month")
    assert (month.records, month.revenue, month.new_clients, month.load) == (3, Decimal(135), 1, 19)
