class DomainError(Exception):
    status_code = 400
    message = "Некорректный запрос"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class NotFound(DomainError):
    status_code = 404
    message = "Не найдено"


class Conflict(DomainError):
    status_code = 409


class Unauthorized(DomainError):
    status_code = 401
    message = "Требуется вход"


class Forbidden(DomainError):
    status_code = 403
    message = "Недостаточно прав"


class Unprocessable(DomainError):
    status_code = 422


class UnpNotFound(NotFound):
    message = "УНП не найден в реестре"


class RegistryUnavailable(DomainError):
    status_code = 503
    message = "Реестр налогоплательщиков временно недоступен, попробуйте позже"


class SlotTaken(Conflict):
    message = "Это время уже заняли, выберите другое"


class CalendarUnavailable(DomainError):
    status_code = 502
    message = "Google Календарь недоступен, попробуйте позже"


class AssistantUnavailable(DomainError):
    status_code = 503
    message = "AI-администратор временно недоступен, попробуйте позже"


class QuotaExhausted(DomainError):
    status_code = 402
    message = "Лимит минут на сегодня исчерпан"


class InvalidCredential(DomainError):
    message = "Не удалось подключиться, проверьте данные"


class ClientBlocked(DomainError):
    status_code = 403
    message = "Запись недоступна. Свяжитесь с организацией"
