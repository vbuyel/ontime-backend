"""Default workflows installed at signup, published unless marked. The owner edits them like any other workflow."""

from dataclasses import dataclass, field
from typing import Any

SUBJECT = "Ваша запись в «{{org.name}}»"


@dataclass(frozen=True)
class Template:
    name: str
    trigger_key: str
    steps: list[dict[str, Any]]
    trigger_params: dict[str, Any] = field(default_factory=dict)
    published: bool = True


def notice(text: str, subject: str = SUBJECT) -> list[dict[str, Any]]:
    """The same text to the client's Telegram and email; a channel the client lacks is skipped."""
    return [
        {"key": "send_telegram", "params": {"text": text}},
        {"key": "send_email", "params": {"subject": subject, "text": text}},
    ]


TEMPLATES = {
    "record_created": Template(
        "Новая запись",
        "record_created",
        notice(
            "Заявка принята: {{service.title}}, {{master.name}}, {{record.date}} в {{record.time}}. "
            "«{{org.name}}» подтвердит её до {{record.confirm_by}}. Отменить или перенести: {{cancel_link}}"
        ),
    ),
    "confirmation_request": Template(
        "Подтверждение записи",
        "record_created",
        [
            {
                "key": "request_confirmation",
                "params": {
                    "text": "Новая заявка: {{service.title}}, {{master.name}}, {{record.date}} в {{record.time}}. "
                    "Клиент: {{client.name}}, {{client.phone}}. Подтвердите до {{record.confirm_by}} — "
                    "иначе заявка закроется сама, а время освободится."
                },
            }
        ],
    ),
    "record_confirmed": Template(
        "Запись подтверждена",
        "record_confirmed",
        notice(
            "Запись подтверждена: {{service.title}}, {{master.name}}, {{record.date}} в {{record.time}}. "
            "Отменить или перенести: {{cancel_link}}"
        ),
    ),
    "record_declined": Template(
        "Заявка отклонена",
        "record_declined",
        notice(
            "«{{org.name}}» не сможет принять вас {{record.date}} в {{record.time}}. "
            "Выберите другое время: {{booking_link}}"
        ),
    ),
    "reminder_24h": Template(
        "Напоминание за 24 ч",
        "before_visit",
        notice(
            "Напоминаем: завтра в {{record.time}} — {{service.title}} в «{{org.name}}». "
            "Отменить или перенести: {{cancel_link}}"
        ),
        {"hours": 24},
    ),
    "reminder_2h": Template(
        "Напоминание за 2 ч",
        "before_visit",
        notice("Ждём вас сегодня в {{record.time}}, «{{org.name}}»."),
        {"hours": 2},
    ),
    "record_changed": Template(
        "Запись изменена", "record_changed", notice("Ваша запись перенесена: {{record.date}} в {{record.time}}.")
    ),
    "record_cancelled": Template(
        "Запись отменена",
        "record_cancelled",
        notice("Запись на {{record.date}} {{record.time}} отменена. Записаться снова: {{booking_link}}"),
    ),
    "waitlist": Template(
        "Освободилось время",
        "slot_freed",
        [
            {
                "key": "notify_waitlist",
                "params": {
                    "subject": "Освободилось время в «{{org.name}}»",
                    "text": "Освободилось время: {{service.title}}, {{record.date}} в {{record.time}}. "
                    "Успейте записаться: {{booking_link}}",
                },
            }
        ],
    ),
    "calendar_conflict": Template(
        "Пересечение с Google Календарём",
        "calendar_conflict",
        [
            {
                "key": "notify_owner",
                "params": {
                    "text": "Google-событие пересекается с записью: «{{event.title}}» {{event.date}} {{event.time}}, "
                    "мастер {{master.name}}. Клиент: {{client.name}}, {{client.phone}}, {{service.title}} "
                    "в {{record.time}}. Запись сохранена — перенесите её или событие."
                },
            }
        ],
    ),
    "win_back": Template(
        "Возвращение",
        "inactive_clients",
        notice("{{client.name}}, давно вас не видели! Запишитесь: {{booking_link}}", "Ждём вас в «{{org.name}}»"),
        {"days": 60},
        published=False,  # marketing: the owner decides to start it
    ),
    "telegram_ai": Template("Telegram → AI", "telegram_message", [{"key": "ai_reply"}]),
    "web_chat_ai": Template("Веб-чат → AI", "web_chat_message", [{"key": "ai_reply"}]),
}
