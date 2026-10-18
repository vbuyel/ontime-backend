"""Plain-text bodies of booking notifications.

Used for Telegram messages and for the e-mail sent to staff. Everything here is plain
text on purpose: the values come from tenants (service, master and client names), and
Telegram is always called *without* ``parse_mode``, so nothing can be interpreted as
markup. The e-mail path HTML-escapes the same strings when it renders the notice
template.

Messages for staff carry the client's name but never their phone or e-mail: a master's
view of client contact details is restricted per business, and a push must not route
around that.
"""
from __future__ import annotations

from collections.abc import Mapping

REMINDER_PREFIX = "booking.reminder."

_CUSTOMER_TITLES = {
    "booking.held": "Запись ожидает подтверждения",
    "booking.confirmed": "Запись подтверждена",
    "booking.rescheduled": "Запись перенесена",
    "booking.cancelled": "Запись отменена",
}
_STAFF_TITLES = {
    "booking.held": "Новая запись — нужно подтверждение",
    "booking.confirmed": "Запись подтверждена",
    "booking.rescheduled": "Запись перенесена",
    "booking.cancelled": "Запись отменена",
}
_REMINDER_TITLE = "Напоминание о записи"


def _title(kind: str, titles: Mapping[str, str]) -> str:
    if kind.startswith(REMINDER_PREFIX):
        return _REMINDER_TITLE
    return titles.get(kind, "Обновление записи")


def _when(context: Mapping[str, str]) -> str:
    return f"{context['date']} {context['time']}"


def customer_text(kind: str, context: Mapping[str, str]) -> str:
    return (
        f"{_title(kind, _CUSTOMER_TITLES)}\n"
        f"{context['service_name']} — {context['personnel_name']}\n"
        f"{_when(context)}"
    )


def staff_message(kind: str, context: Mapping[str, str]) -> tuple[str, str]:
    """``(subject, body)``; the body doubles as the Telegram text."""
    title = _title(kind, _STAFF_TITLES)
    body = (
        f"{title}\n"
        f"Клиент: {context['customer_name']}\n"
        f"{context['service_name']} — {context['personnel_name']}\n"
        f"{_when(context)}"
    )
    return title, body


REPLY_CONFIRMED = "Спасибо, ждём вас! ✅"
REPLY_ASK_CANCEL = "Отменить запись?"
REPLY_CANCELLED = "Запись отменена ❌"
REPLY_INACTIVE = "Эта запись уже неактивна."
REPLY_STALE = "Эта кнопка больше не работает."


def visit_summary(title: str, context: Mapping[str, str]) -> str:
    """A visit under a heading: the text that replaces a pressed reminder."""
    return (
        f"{title}\n"
        f"{context['service_name']} — {context['personnel_name']}\n"
        f"{_when(context)}"
    )


def unconfirmed_message(context: Mapping[str, str]) -> tuple[str, str]:
    """``(subject, body)`` for staff: the client did not answer the reminder."""
    title = "Клиент не подтвердил визит"
    body = (
        f"{title}\n"
        f"Клиент: {context['customer_name']}\n"
        f"{context['service_name']} — {context['personnel_name']}\n"
        f"{_when(context)}"
    )
    return title, body
