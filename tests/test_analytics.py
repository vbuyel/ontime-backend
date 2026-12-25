from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.domain._analytics import Report, Totals
from sqlalchemy.orm import Session

from app.domain.entities import Client, Organization, Record, Staff
from app.domain.services.analytics import AnalyticsService
from app.domain.services.cabinet_analytics import cents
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


def test_native_reports_keep_cents_statuses_and_missing_days() -> None:
    assert cents(Decimal("99999999.99")) == 9_999_999_999
    assert Totals(2, 201).average_check == Decimal("1.00")
    assert Totals(2, 203).average_check == Decimal("1.02")
    assert Totals(0, 0).average_check is None
    assert Totals(3, 100).change(0) is None
    assert Totals(3, 100).change(300) == -66.7

    report = Report()
    assert report.statuses() == []
    report.add(1, 1, (10, "Анна"), (2, "Стрижка"), 2, 1, 3005, 0)
    report.add(3, None, (11, "Даша"), (3, "Маникюр"), 1, 1, 1550, 0)
    assert report.total.revenue == Decimal("45.55")
    assert report.statuses() == [("pending", 1, 33.3), ("confirmed", 2, 66.7)]
    assert [str(row.revenue) for row in report.daily(1, 3)] == ["30.05", "0.00", "15.50"]
    assert report.locations([1], Report(), {}, "records").rows[0].total.records == 2
    assert report.managers({7: {1}})[0][1].records == 2


def test_native_rankings_use_id_to_resolve_ties_and_limit_to_ten() -> None:
    report = Report()
    for key in range(12, 0, -1):
        report.add(1, key, (key, "Мастер"), (key, "Услуга"), 1, 1, 100, 0)
    report.add(1, 12, (12, "Мастер"), (12, "Услуга"), 1, 1, 100, 0)
    for ranking in (report.top_staff(), report.top_services()):
        assert [label[0] for label, _ in ranking] == [12, *range(1, 10)]
    assert [id_ for id_, _ in report.managers({1: {1}, 2: {12}, 3: {1}, 4: set()})] == [2, 1, 3, 4]
