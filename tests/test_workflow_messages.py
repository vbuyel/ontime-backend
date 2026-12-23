from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from app.domain.workflows._messages import MessagePlan
from jinja2 import TemplateSyntaxError, UndefinedError
from jinja2.exceptions import SecurityError

from app.domain.events import Tick
from app.domain.workflows.actions import Check, Condition
from app.domain.workflows.nodes import MAX_CACHED_LENGTH, Fire, RunContext, templates
from app.domain.workflows.registry import TRIGGERS
from app.domain.workflows.templates import TEMPLATES
from app.domain.workflows.triggers import Days, InactiveClients, Moment, Schedule

MONDAY = datetime(2030, 1, 13, 21, 0, 45, tzinfo=UTC)  # 00:00 on Monday in Minsk


def context(**data: Any) -> RunContext:
    return RunContext(Mock(), Mock(id=5), data, MONDAY, Mock())


def test_all_builtin_letters_and_subjects_have_equivalent_native_plans() -> None:
    common = {"org": {"name": "Салон"}, "booking_link": "/b/abc", "cancel_link": "/c/xyz"}
    for workflow in TEMPLATES.values():
        variables = TRIGGERS[workflow.trigger_key].sample | common
        for step in workflow.steps:
            for name in ("text", "subject"):
                if source := step.get("params", {}).get(name):
                    plan = MessagePlan.compile(templates.parse(source))
                    assert plan is not None
                    assert plan.render(variables, {}) == templates.from_string(source).render(variables)


def test_overrides_replace_the_whole_object_for_one_recipient_only() -> None:
    ctx = context(client={"name": "Анна", "phone": "1"}, link="A")
    source = "{{client.name}} {{client.phone}} {{client.name}}: {{link}}"
    assert ctx.render(source) == "Анна 1 Анна: A"
    assert ctx.render(source, client={"name": "Ян", "phone": "2"}, link=None) == "Ян 2 Ян: None"
    with pytest.raises(UndefinedError):
        ctx.render(source, client={"name": "Ира"})
    assert context(client={"name": "Боб", "phone": "3"}, link="B").render(source) == "Боб 3 Боб: B"
    assert ctx.render(source) == "Анна 1 Анна: A"


@pytest.mark.parametrize(
    "source",
    [
        "",
        "Привет 🌿\r\n{# comment #} {{- value -}} / {{obj.data.count}}\n",
        "{{ value }} {{obj.paid}} {{obj.price}} {{obj.null}}",
        "{% if value %}{{ value|upper }}{% endif %}",
        "{{ obj['items'] }}",
        "{{ unknown|default('запасной') }}",
        "{{ obj.items()|list }}",
        "{{ obj }}",
        "x" * (MAX_CACHED_LENGTH + 1) + "{{value}}",
    ],
    ids=["empty", "trim", "values", "filter", "subscript", "default", "method", "dictionary", "long"],
)
def test_text_and_expressions_follow_the_sandbox(source: str) -> None:
    ctx = context(value="<чай>", obj={"items": "A", "data": {"count": 0}, "null": None, "paid": False, "price": 0.1})
    assert ctx.render(source) == templates.from_string(source).render(ctx.variables)


def test_sandbox_errors_are_not_hidden() -> None:
    ctx = context(client={"name": "Иван"})
    with pytest.raises(UndefinedError):
        ctx.render("{{client.unknown}}")
    with pytest.raises(SecurityError):
        ctx.render("{{client.__class__}}")
    with pytest.raises(TemplateSyntaxError):
        ctx.render("{{client.")


@pytest.mark.parametrize(
    ("actual", "operator", "value", "passed"),
    [
        (None, "empty", "", True),
        ("", "filled", "", False),
        (0, "filled", "", True),
        (False, "empty", "", False),
        (0, "equals", "0", True),
        (None, "equals", "None", True),
        ("Б", "not_equals", "б", True),
        ("Ёлка", "contains", "ёЛ", True),
        (False, "contains", "false", False),
    ],
)
def test_condition_preserves_empty_string_and_unicode_rules(
    actual: Any, operator: str, value: str, passed: bool
) -> None:
    ctx = context(client={"meta": {"code": actual}})
    check = Check(field="client.meta.code", operator=operator, value=value)
    assert ctx.value(check.field) == actual
    assert Condition().run(ctx, check) == {"passed": passed}


def test_missing_paths_do_not_access_object_attributes() -> None:
    ctx = context(client={"name": "Ян"})
    for path in ["client.email", "client.name.upper", "client.items", "missing.key"]:
        assert ctx.value(path) is None
        assert ctx.matches(path, "empty", "")


def test_off_schedule_ticks_do_not_read_the_audience() -> None:
    ctx = context()
    assert Schedule().match(ctx, Tick(MONDAY), Moment(weekday="sun", time="00:00")) == []
    assert Schedule().match(ctx, Tick(MONDAY), Moment(time="00:01")) == []
    assert InactiveClients().match(ctx, Tick(MONDAY), Days()) == []
    assert not ctx.session.mock_calls


def test_scheduled_contacts_keep_their_order_and_minsk_minute_key() -> None:
    ctx = context()
    contacts = [{"name": "Ия", "email": None, "phone": "2"}, {"name": "Лев", "email": "l@example.org", "phone": "1"}]
    ctx.session.scalars.return_value = [SimpleNamespace(**data) for data in contacts]
    expected = [Fire({"client": data}, f"schedule:2030-01-14 00:00:{data['phone']}") for data in contacts]
    assert Schedule().match(ctx, Tick(MONDAY), Moment(weekday="mon", time="00:00")) == expected
    assert Schedule().match(ctx, Tick(MONDAY.replace(second=0)), Moment(time="00:00")) == expected


def test_inactivity_key_changes_only_after_another_visit() -> None:
    ctx = context()
    client = SimpleNamespace(phone="2", email=None, name="Ия")
    visit = MONDAY - timedelta(days=61)
    ctx.session.execute.return_value = [(client, visit)]
    when = MONDAY + timedelta(hours=11)
    first = InactiveClients().match(ctx, Tick(when), Days())
    assert first[0].dedupe_key == f"inactive:2:{visit.isoformat()}"
    assert InactiveClients().match(ctx, Tick(when + timedelta(days=1)), Days()) == first
    ctx.session.execute.return_value = [(client, visit + timedelta(days=1))]
    assert InactiveClients().match(ctx, Tick(when + timedelta(days=2)), Days()) != first
