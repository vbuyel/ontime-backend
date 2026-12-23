"""Russian calendar names and price separators shared by the assistant and workflows."""

from functools import partial

from babel.dates import get_day_names, get_month_names
from babel.numbers import format_decimal, get_decimal_symbol, get_group_symbol

from app.domain._appointment_text import AppointmentText
from app.domain.clock import MINSK

_months = get_month_names("wide", context="format", locale="ru")
_days = get_day_names("wide", locale="ru")
appointments = AppointmentText(
    MINSK,
    [_months[i] for i in range(1, 13)],
    [_days[i] for i in range(7)],
    get_decimal_symbol("ru"),
    get_group_symbol("ru"),
    partial(format_decimal, locale="ru"),
)
