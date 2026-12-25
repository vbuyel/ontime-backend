from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from random import Random

import pytest
from sqlalchemy.orm import Session

from app.domain import _client_history
from app.domain.entities import Client, Organization, Record, Staff
from app.domain.services.clients import ClientService
from tests.conftest import Salon


def test_history_matches_reference_on_unsorted_visits() -> None:
    rng = Random(5198)
    for size in range(60):
        visits = []
        for i in range(size):
            start = rng.randint(-15, 5)
            visits.append(
                (2**40 + i, start, start + rng.randint(1, 7), rng.choice([True, False]), rng.randrange(10000))
            )
        rng.shuffle(visits)
        history = _client_history.summarize(visits, now=0)
        expected = []
        completed = []
        for i, (_, _, end, confirmed, _) in enumerate(visits):
            status = "pending" if not confirmed else "confirmed" if end > 0 else "done"
            expected.append((i, status))
            if status == "done":
                completed.append(i)
        expected.sort(key=lambda item: (visits[item[0]][1], visits[item[0]][0]), reverse=True)
        assert history.items == expected
        assert history.visits_count == len(completed)
        assert history.revenue_cents == sum(visits[i][4] for i in completed)
        assert history.last_visit_index == max(completed, key=lambda i: visits[i][2], default=None)


def test_native_revenue_cannot_wrap() -> None:
    with pytest.raises(OverflowError):
        _client_history.summarize([(1, 1, 2, True, 2**63 - 1), (2, 2, 3, True, 1)], now=3)


def test_card_agrees_with_client_list_at_visit_boundary(session: Session, org: Organization, salon: Salon) -> None:
    now = datetime(2031, 3, 10, 10, tzinfo=UTC)
    hour = timedelta(hours=1)
    tick = timedelta(microseconds=1)
    client = Client(organization_id=org.id, name="Ольга", phone="+375290000001")
    other = Staff(organization_id=org.id, name="Анна")
    salon.service.price = Decimal("99999999.99")
    session.add_all([client, other])
    session.flush()
    service = ClientService(session, lambda: now.astimezone(timezone(timedelta(hours=3))))
    empty = service.get_card(org, client.id)
    assert (empty.records, empty.visits_count, str(empty.revenue), empty.last_visit_at) == ([], 0, "0", None)

    def visit(staff: Staff, start: datetime, end: datetime, confirmed: bool = True) -> Record:
        return Record(
            client=client,
            service=salon.service,
            staff=staff,
            starts_at=start,
            ends_at=end,
            created_at=start - hour - 5 * tick,
            confirmed_at=start - hour if confirmed else None,
        )

    long = visit(salon.master, now - 4 * hour, now)
    short = visit(other, now - 3 * hour, now - 2 * hour)
    pending = visit(other, now - 6 * hour, now - 5 * hour, False)
    ongoing = visit(other, now - hour, now + tick)
    session.add_all([short, long, pending, ongoing])
    session.flush()
    card = service.get_card(org, client.id)
    [summary] = service.list_clients(org)
    assert [(r.id, r.status) for r in card.records] == [
        (ongoing.id, "confirmed"),
        (short.id, "done"),
        (long.id, "done"),
        (pending.id, "pending"),
    ]
    assert [r.confirm_by for r in card.records] == [None, None, None, pending.confirm_by]
    assert card.visits_count == summary.visits_count == 2
    assert card.last_visit_at == summary.last_visit_at == now
    assert card.revenue == summary.revenue == Decimal("199999999.98")
