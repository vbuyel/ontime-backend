# План реализации MVP: OnTime Backend

Данный документ описывает пошаговый план внедрения недостающих элементов для достижения стадии MVP. В плане учтены текущая архитектура базы данных (PostgreSQL, SQLAlchemy 2.0) и кодовая база (FastAPI). Выбор технологий (на основе `skills` и `mcp` best-practices) сделан с упором на асинхронную экосистему Python.

> **Аудит от 2026-10-03**: план расширен с 6 до 29 пунктов по результатам полного анализа кодовой базы. Пункты 1–6 — оригинальные бизнес-фичи. Пункты 7–18 — пропущенные технические и функциональные недоработки. Пункты 19–29 — QA-находки (баги в текущем коде, edge cases, процессные пробелы).

---

# Часть I — Бизнес-фичи (оригинальный план)

---

## 1. Финансы Бизнеса (Биллинг и Подписки)
**Проблема:** Эндпоинты в `api/v1/billing.py` возвращают `501 Not Implemented`. Нет системы подписок и штрафов (20/40/60%).
**Бизнес-модель:** Гибридная (База + Лимиты). Бизнес платит фиксированную базу (включающую N мастеров). При добавлении мастеров сверх лимита стоимость подписки увеличивается.
**Технологии для Python:**
*   **Платежный шлюз:** `stripe` (Stripe Subscriptions с тарификацией "Per-seat" + Base fee).
*   **Фоновые задачи (Cron):** `APScheduler` (с `SQLAlchemyJobStore`) или `ARQ` для запуска ежедневной проверки просрочек.

**Пошаговое внедрение:**
1.  **БД:** 
    * Создать миграцию для таблиц `subscriptions` (ID в Stripe, статус, дата оплаты) и `invoices` (счета, пени).
    * В таблицу `organizations` добавить поле `subscription_tier` и `max_personnel_included` (базовый лимит).
2.  **API:** Дописать методы в `services/billing/service.py` для создания подписки через Stripe API при регистрации Бизнеса.
3.  **Ограничения (Guards):** В модуле `PersonnelService.create()` добавить проверку: перед созданием мастера проверять, не превышен ли лимит тарифа. Если превышен — требовать апгрейд подписки (или автоматически добавлять +$X к ежемесячному счету в Stripe).
4.  **Cron Task:** Реализовать задачу `process_overdue_and_purges`:
    *   Выборка `organizations` с просроченной оплатой (`due_date < now()`).
    *   Расчет дней просрочки и обновление `penalty_percentage` (20, 40, 60).
    *   Для `days_overdue >= 28`: вызов сервиса удаления `OrganizationService.delete()` с каскадным удалением.

> **⚠️ Зависимость (добавлена при аудите):** Шаг 4 невозможен без реализации `OrganizationService.delete()` — см. **п.10 (DELETE-операции)**. Эндпоинт `DELETE /organizations/{id}` сейчас возвращает 501.

---

## 2. Финансы Клиента (Комиссия 2.5%, Оплата и Отмена)
**Проблема:** Не учитывается выручка платформы (наценка поверх стоимости), отсутствует логика выбора времени оплаты и правило "5 часов", а также удаление из календаря при отмене.
**Технологии для Python:** 
*   **Stripe Connect & Stripe SetupIntents:** Для сохранения карты клиента (привязка без моментального списания) для последующего снятия комиссии.
*   **APScheduler / Celery:** Для отложенных задач (проверка "осталось 5 часов до услуги").

**Пошаговое внедрение:**
1.  **БД:** Обновить таблицу `bookings` (добавить поля `payment_type` (наличные/карта/потом), `platform_fee_charged` (bool)). Обновить `payment_transactions`.
2.  **Логика наценки:** Итоговая цена = Стоимость услуги * 1.025. Бизнес получает 100% от изначальной стоимости, платформа получает 2.5% сверху.
3.  **Оплата сразу vs Оплата потом:** 
    *   *Оплата сразу:* Stripe списывает всю итоговую сумму. Платформа удерживает свои 2.5%, остальное направляется Бизнесу.
    *   *Оплата потом:* Токенизация карты клиента (SetupIntent). Происходит только резервация слота и добавление события в Google Calendar мастера и админа.
4.  **Правило "5 часов":** Фоновая задача (Cron) каждую минуту проверяет бронирования со статусом "Оплата потом". Если `start_time - now() <= 5 часов` и комиссия еще не списана: 
    * С карты списывается 2.5% комиссии платформы.
    * Отправляется триггер в `NotificationService` для рассылки Email и Viber.
5.  **Отмена бронирования:** Клиент может отменить запись в любой момент (через API `DELETE /bookings/{id}`). При этом должен срабатывать Event-listener, который отправляет запрос в Google Calendar API на удаление события (Delete Event) из календарей мастера и администратора.
6.  **Оплата AI:** Создать отдельный Stripe Product для клиентов (ежемесячная подписка). Добавить таблицу `customer_subscriptions` для проверки доступа к генерации AI.

> **⚠️ Зависимости (добавлены при аудите):**
> - Шаг 5 невозможен без реализации `DELETE /bookings/{id}` — сейчас 501. См. **п.10 (DELETE-операции)**.
> - Для `payment_transactions` нет ни сервиса (`PaymentService`), ни репозитория. Таблица в БД есть, но слой бизнес-логики отсутствует.
> - 🐛 QA: статус `held` не имеет TTL — слот заблокирован навсегда, если клиент не подтвердит. См. **п.22 (TTL для held)**.

---

## 3. Отзывы о мастерах (Reviews)
**Проблема:** Полностью отсутствует функционал отзывов.
**Технологии для Python:** Стандартный стек проекта (FastAPI + SQLAlchemy + Pydantic).

**Пошаговое внедрение:**
1.  **БД:** Миграция для таблицы `reviews`: `id`, `organization_id`, `customer_id`, `personnel_id`, `booking_id`, `rating` (1-5), `comment`, `created_at`.
2.  **Service:** Создать `ReviewService` с проверкой: отзыв можно оставить только если `Booking` находится в статусе `completed`.
3.  **API:** Добавить `POST /personnel/{id}/reviews` и `GET /personnel/{id}/reviews` в `api/v1/personnel.py`. Добавить агрегацию рейтинга (average) при выдаче мастера.

---

## 4. Перенос данных с платформ-аналогов (Zen24)
**Проблема:** Нет возможности миграции базы клиентов и услуг Бизнеса.
**Технологии для Python:** 
*   **Парсинг:** Встроенный модуль `csv` (или `pandas`, если файлы сложные).
*   **Валидация:** Строгая валидация импортируемых строк через существующие `Pydantic` модели (`CustomerCreate`, `ServiceCreate`).

**Пошаговое внедрение:**
1.  **API:** Создать `POST /integrations/import/zen24` принимающий `UploadFile` (FastAPI).
2.  **Логика:**
    *   Прочитать CSV/JSON файл.
    *   Запустить маппинг полей (Zen24 format -> OnTime format).
    *   Обернуть создание сущностей (`CatalogService.create`, `CustomerService.create`) в единую БД транзакцию (`_transaction()`), чтобы в случае ошибки парсинга база не сломалась.

---

## 5. AI Result (Образ результата для клиента)
**Проблема:** Нет интеграции с генеративными сетями.
**Технологии для Python:**
*   **Генерация:** Пакет `openai` (DALL-E 3) или `stability-sdk` (Stable Diffusion) для генерации изображений по тексту.
*   **Хранение файлов:** Интеграция с AWS S3 / Google Cloud Storage (библиотеки `boto3` или `google-cloud-storage`), так как хранить картинки в БД (PostgreSQL) нельзя (антипаттерн).

**Пошаговое внедрение:**
1.  **БД:** Создать таблицу `ai_results`: `id`, `customer_id`, `service_id`, `prompt`, `image_url`.
2.  **Storage:** Настроить бакет S3 для хранения картинок, написать адаптер `StorageService`.
3.  **API:** Эндпоинт `POST /ai/generate-result` -> вызывает OpenAI API -> сохраняет картинку в S3 -> сохраняет ссылку в `ai_results` -> возвращает клиенту.

> **💡 Синергия (добавлена при аудите):** `StorageService` из шага 2 следует объединить с п.16 (Портфолио мастеров) — оба требуют S3/GCS адаптер для загрузки изображений.

---

## 6. Интеграции с мессенджерами и календарем
**Проблема:** Сделан только Email. Календарь — это пустая заглушка.
**Технологии для Python:**
*   **Telegram:** `aiogram` (самый мощный асинхронный фреймворк для TG ботов).
*   **Viber:** Официальный `viberbot-python` (или асинхронные HTTP запросы через `httpx`).
*   **Google Calendar:** `google-api-python-client` и `google-auth-oauthlib`.

**Пошаговое внедрение:**
1.  **Telegram (Техподдержка):** Настроить Webhook от Telegram API на FastAPI эндпоинт (`POST /webhooks/telegram`). Сообщения от пользователей пересылать в админский чат/систему.
2.  **Viber (Push-уведомления):** Расширить класс `NotificationService` (в `services/notifications/service.py`). По аналогии с `_dispatch_email` добавить `_dispatch_viber`, который через `httpx` будет дергать Viber API для отправки сообщений.
3.  **Google Calendar:**
    *   Реализовать OAuth2 flow (`/auth/google/login`, `/auth/google/callback`) для Бизнеса.
    *   Сохранять access/refresh токены в БД (с шифрованием!).
    *   В `IntegrationService` переписать метод `handle` так, чтобы при событии `booking.confirmed` шел реальный POST-запрос в Google Calendar API (вставка события) через клиент `google-api-python-client`.

> **⚠️ Зависимость (добавлена при аудите):** Для хранения Google OAuth tokens нужна новая миграция (таблица `google_oauth_tokens`: `id`, `organization_id`, `access_token_encrypted`, `refresh_token_encrypted`, `expires_at`, `scopes`). Это не указано в текущем шаге 3.

> **🐛 QA (добавлено при аудите):** Текущий Email-канал содержит баги — UUID вместо имён в уведомлениях (п.19) и неправильный шаблон для `held` (п.20). Исправить **до** добавления Viber-канала, иначе баги распространятся и туда.

---

# Часть II — Технические недоработки (выявлены при аудите 2026-10-03)

> Пункты ниже отсортированы по приоритету: P0 (блокеры безопасности) → P1 (без них невозможны бизнес-фичи) → P2 (качество и UX) → P3 (инфраструктура).

---

## 7. 🔴 P0 — Авторизация и RBAC (Role-Based Access Control)
**Проблема:** JWT-аутентификация реализована (`AuthService`, `security.py`), но **не применяется** на бизнес-эндпоинтах. Все мутирующие операции (`POST /bookings`, `POST /services`, `POST /personnel`, `POST /organizations`) доступны **без токена**. В `dependencies.py` есть готовая функция `get_current_user()`, но ни один роутер её не использует. Поле `role` в таблице `users` (`admin`, `staff`, `customer`) не используется для разграничения доступа.
**Технологии для Python:**
*   **Guards:** FastAPI `Depends()` с кастомными dependency-функциями.
*   **Декораторы ролей:** Функция `require_role("admin", "staff")` возвращающая `Depends`.

**Пошаговое внедрение:**
1.  **Auth Middleware:** Добавить `Depends(get_current_user)` на все мутирующие эндпоинты (`POST`, `PUT`, `PATCH`, `DELETE`) в роутерах `organizations.py`, `catalog.py`, `personnel.py`, `bookings.py`, `customers.py`.
2.  **RBAC Guard:** Создать `api/guards.py` с функцией:
    ```python
    def require_role(*allowed_roles: str):
        def guard(user: UserResponse = Depends(get_current_user)):
            if user.role not in allowed_roles:
                raise HTTPException(403, "Insufficient permissions")
            return user
        return Depends(guard)
    ```
3.  **Tenant-Scope Guard:** Проверка, что `organization_id` из JWT-claims совпадает с `organization_id` запрашиваемого ресурса. Запретить cross-tenant доступ на уровне API.
4.  **Применить роли:**
    *   `admin` — полный доступ к своей организации (CRUD персонала, услуг, бронирований, аналитика, биллинг).
    *   `staff` — чтение расписания, управление своими бронированиями.
    *   `customer` — создание бронирований, просмотр своих записей и отзывов.

---

## 8. 🔴 P0 — Централизованная конфигурация и безопасность секретов
**Проблема:** Конфигурация разбросана по коду через `os.environ.get()` с небезопасными дефолтами. В `services/auth/security.py` SECRET_KEY имеет дефолтное значение `"change-me-in-production"` — это прямая уязвимость. `.env.example` не содержит `SECRET_KEY` и `ALGORITHM`.
**Технологии для Python:**
*   **Конфигурация:** `pydantic-settings` (типизированная валидация переменных окружения при старте приложения).

**Пошаговое внедрение:**
1.  **Модуль:** Создать `core/config.py`:
    ```python
    from pydantic_settings import BaseSettings

    class Settings(BaseSettings):
        database_url: str
        secret_key: str  # Без дефолта — приложение не запустится без ключа
        algorithm: str = "HS256"
        access_token_expire_minutes: int = 30
        refresh_token_expire_days: int = 7
        cors_origins: list[str] = ["*"]
        smtp_host: str = "localhost"
        smtp_port: int = 1025
        # ... остальные переменные
        
        model_config = {"env_file": ".env"}
    
    settings = Settings()
    ```
2.  **Рефакторинг:** Заменить все вызовы `os.environ.get()` в `security.py`, `smtp.py`, `main.py`, `engine.py` на импорт `from core.config import settings`.
3.  **Убрать дефолт** `"change-me-in-production"` — приложение должно падать при старте без `SECRET_KEY`.
4.  **Обновить `.env.example`:** Добавить `SECRET_KEY=`, `ALGORITHM=HS256`, `FRONTEND_URL=`.

---

## 9. 🟠 P1 — UPDATE/PATCH-операции (редактирование ресурсов)
**Проблема:** Во всём проекте нет ни одного `PUT` или `PATCH` эндпоинта. Невозможно обновить название организации, стоимость услуги, данные мастера, профиль клиента или пользователя. Без этого работа админ-панели невозможна.
**Технологии для Python:** Стандартный стек проекта (FastAPI + SQLAlchemy + Pydantic).

**Пошаговое внедрение:**
1.  **Pydantic-модели:** Для каждого домена создать `*Update` схему с опциональными полями:
    ```python
    class OrganizationUpdate(BaseModel):
        name: str | None = None
        timezone: str | None = None
    ```
2.  **Service-методы:** Добавить `update(item_id, data)` в каждый сервис (`OrganizationService`, `CatalogService`, `PersonnelService`, `CustomerService`).
3.  **Repository-методы:** Добавить `update()` в каждый репозиторий с `SELECT FOR UPDATE` + `UPDATE ... SET`.
4.  **API эндпоинты:** Добавить `PATCH` роуты:
    *   `PATCH /organizations/{id}` — обновить название, timezone.
    *   `PATCH /services/{id}` — обновить стоимость, длительность, название, active-флаг.
    *   `PATCH /personnel/{id}` — обновить имя, bio, рабочие часы.
    *   `PATCH /customers/{id}` — обновить телефон, email, имя.
    *   `PATCH /auth/me` — обновить email, пароль текущего пользователя.
5.  **Версионирование услуг:** При обновлении поля `cost` или `duration_minutes` в таблице `services` — инкрементировать `version` (уже есть колонка). Это гарантирует, что ранее созданные бронирования сохраняют исходную стоимость.

---

## 10. 🟠 P1 — DELETE-операции (16 заглушек)
**Проблема:** 16 `DELETE` эндпоинтов возвращают `501 Not Implemented`. Без них невозможны: отмена бронирования (п.2), каскадное удаление организации (п.1), logout, и базовое управление ресурсами.
**Технологии для Python:** Стандартный стек + soft-delete паттерн.

**Пошаговое внедрение:**
1.  **Soft-Delete паттерн:** Для ресурсов с историческими данными (personnel, services, customers) использовать soft-delete:
    *   Добавить миграцию: колонка `deleted_at` (nullable `TIMESTAMPTZ`) в таблицы `personnel`, `services`, `customer_profiles`.
    *   Обновить все `list_all` запросы: `WHERE deleted_at IS NULL`.
2.  **Hard-Delete:** Для ресурсов без исторической ценности — каскадное удаление:
    *   `DELETE /organizations/{id}` — каскадный hard-delete всех зависимых таблиц (PostgreSQL `ON DELETE CASCADE` уже настроен).
    *   `DELETE /bookings/{id}` — перевод в статус `cancelled` (через существующую state-machine `transition()`).
    *   `DELETE /personnel/{id}/working-hours/{id}` — hard-delete записи рабочих часов.
    *   `DELETE /personnel/{id}/schedule-exceptions/{id}` — hard-delete исключения.
    *   `DELETE /personnel/{id}/services/{id}` — удаление связи из junction-таблицы `personnel_services`.
3.  **Auth-операции:**
    *   `DELETE /auth/sessions/current` — отозвать refresh-токены текущего пользователя (уже есть `revoke_user_tokens()` в `UserStore`).
    *   `DELETE /auth/me` — soft-delete: `is_active = false` + отзыв всех токенов.
4.  **Service-методы:** Дописать `delete()` / `soft_delete()` в соответствующих сервисах и репозиториях.
5.  **Event-публикация:** При удалении бронирования публиковать `booking.cancelled` для триггера уведомлений и удаления из Google Calendar.

---

## 11. 🟠 P1 — Аналитика (Admin Dashboard)
**Проблема:** В `api/v1/analytics.py` определены 3 эндпоинта с готовыми Pydantic-моделями (`DashboardStatsResponse`, `RevenueAnalyticsResponse`, `BookingsAnalyticsResponse`), но все возвращают `501 Not Implemented`.
**Технологии для Python:** SQL-агрегации через SQLAlchemy (`func.count`, `func.sum`, `func.avg`).

**Пошаговое внедрение:**
1.  **Service:** Создать `services/analytics/service.py` с `AnalyticsService`:
    *   `get_dashboard(org_id)` — агрегация из `bookings` (сегодня) + `payment_transactions` (выручка за месяц) + `customer_profiles` (новые за период).
    *   `get_revenue(org_id, month)` — `GROUP BY service_id` + `GROUP BY date` из `bookings WHERE status = 'completed'`.
    *   `get_bookings_stats(org_id, from_date, to_date)` — `COUNT` по статусам.
2.  **Repository:** Создать `database/repositories/analytics.py` с SQL-запросами.
3.  **API:** Убрать `501` заглушки, подключить `Depends(get_analytics_service)`.
4.  **Авторизация:** Только `admin` роль (после реализации п.7).

---

## 12. 🟡 P2 — Rate Limiting и защита от brute-force
**Проблема:** Отсутствует защита от перебора паролей на `/auth/login` и `/auth/forgot-password`. Нет throttling на публичных эндпоинтах.
**Технологии для Python:**
*   **Rate Limiter:** `slowapi` (обёртка над `limits`, нативная интеграция с FastAPI).
*   **Хранение счётчиков:** In-memory (для MVP) или Redis (для продакшена).

**Пошаговое внедрение:**
1.  **Установка:** `pip install slowapi`.
2.  **Настройка:** В `main.py`:
    ```python
    from slowapi import Limiter
    from slowapi.util import get_remote_address
    
    limiter = Limiter(key_func=get_remote_address)
    app.state.limiter = limiter
    ```
3.  **Применение:**
    *   `POST /auth/login` — `@limiter.limit("5/minute")`.
    *   `POST /auth/forgot-password` — `@limiter.limit("3/minute")`.
    *   `POST /auth/register` — `@limiter.limit("10/minute")`.
    *   Глобальный лимит на все API — `@limiter.limit("100/minute")`.

---

## 13. 🟡 P2 — Тесты (расширение покрытия)
**Проблема:** Существуют только 2 тестовых файла (`test_auth_and_email.py` — 459 строк, `test_query_optimizations.py` — 199 строк). Не покрыты: Booking lifecycle, Availability, Customer/Personnel/Catalog CRUD, error handling.
**Технологии для Python:**
*   **Тестирование:** `pytest` + `httpx` (async test client для FastAPI).
*   **Фикстуры:** `pytest` fixtures для создания тестовой БД и seed-данных.

**Пошаговое внедрение:**
1.  **Инфраструктура:** Настроить `conftest.py` с `TestClient`, тестовой БД (SQLite in-memory или отдельная PostgreSQL), и фикстурами для seed-данных (организация, услуга, мастер, клиент).
2.  **Приоритетные тест-модули:**
    *   `test_bookings.py` — создание, переходы состояний, конфликты слотов (409), reschedule.
    *   `test_availability.py` — расчёт свободных слотов, перекрытия, рабочие часы.
    *   `test_crud.py` — CRUD для organizations, services, personnel, customers.
    *   `test_error_handling.py` — 404, 409, 422 ответы при некорректных данных.
3.  **Метрика:** Добиться минимум 60% покрытия для MVP.

---

## 14. 🟡 P2 — Поиск и фильтрация
**Проблема:** Все list-эндпоинты поддерживают только `organization_id` + пагинацию. Нет поиска клиентов по телефону/имени, фильтрации бронирований по статусу/дате/мастеру, поиска услуг по ключевым словам.
**Технологии для Python:** SQL `ILIKE`, `WHERE` фильтры через query-параметры FastAPI.

**Пошаговое внедрение:**
1.  **Bookings:**
    *   `GET /bookings?status=confirmed` — фильтр по статусу.
    *   `GET /bookings?personnel_id={id}` — фильтр по мастеру.
    *   `GET /bookings?from_date=2026-10-01&to_date=2026-10-31` — фильтр по диапазону дат.
    *   `GET /bookings?customer_id={id}` — бронирования конкретного клиента.
2.  **Customers:**
    *   `GET /customers?phone=+380...` — поиск по телефону.
    *   `GET /customers?q=Иван` — полнотекстовый поиск по имени (`ILIKE '%query%'`).
3.  **Services:**
    *   `GET /services?active=true` — фильтр по активным услугам.
    *   `GET /services?q=маникюр` — поиск по названию.
4.  **Реализация:** Добавить опциональные query-параметры в роутеры, прокинуть через сервисы в репозитории, расширить SQL-запросы.

---

## 15. 🟡 P2 — Schedule Exceptions (Исключения расписания мастеров)
**Проблема:** Таблица `schedule_exceptions` существует в БД (отпуска, выходные, изменённые часы), но: (а) нет API для управления исключениями, (б) `AvailabilityService` их не учитывает при расчёте слотов — мастер в отпуске будет показан как доступный.
**Технологии для Python:** Стандартный стек проекта.

**Пошаговое внедрение:**
1.  **API:** Добавить эндпоинты в `api/v1/personnel.py`:
    *   `POST /personnel/{id}/schedule-exceptions` — создать исключение (дата, `unavailable: true` или альтернативные часы).
    *   `GET /personnel/{id}/schedule-exceptions` — список исключений мастера.
2.  **AvailabilityService:** Перед генерацией слотов на дату — проверять таблицу `schedule_exceptions`:
    *   Если `unavailable = true` на запрошенную дату — мастер исключается из списка.
    *   Если заданы `work_start` / `work_end` — использовать их вместо стандартных `working_hours`.

---

## 16. 🔵 P3 — Портфолио мастеров (Portfolio)
**Проблема:** Таблица `portfolio_items` существует в БД (`image_url`, `description`, `position`), но нет ни сервиса, ни API, ни интеграции с файловым хранилищем.
**Технологии для Python:**
*   **Загрузка файлов:** FastAPI `UploadFile`.
*   **Хранение:** S3/GCS-адаптер (общий с п.5 — AI Result).

**Пошаговое внедрение:**
1.  **StorageService:** Реализовать общий адаптер (если ещё не создан в рамках п.5):
    ```python
    class StorageService:
        def upload(self, file: UploadFile, path: str) -> str:
            """Загружает файл в S3/GCS, возвращает public URL."""
    ```
2.  **API:** Добавить в `api/v1/personnel.py`:
    *   `POST /personnel/{id}/portfolio` — загрузка изображения (`multipart/form-data`).
    *   `GET /personnel/{id}/portfolio` — список работ мастера (отсортированных по `position`).
    *   `DELETE /personnel/{id}/portfolio/{item_id}` — удаление работы.
3.  **Service:** Создать `PortfolioService` с валидацией (допустимые форматы: JPEG/PNG/WebP, макс. размер файла).

---

## 17. 🔵 P3 — CI/CD Pipeline
**Проблема:** Отсутствует любая автоматизация: нет `.github/workflows/`, `Jenkinsfile` или `gitlab-ci.yml`. Линтинг, type-checking, тесты запускаются только вручную.
**Технологии:** GitHub Actions (или GitLab CI в зависимости от хостинга).

**Пошаговое внедрение:**
1.  **Создать `.github/workflows/ci.yml`:**
    ```yaml
    name: CI
    on: [push, pull_request]
    jobs:
      lint-and-test:
        runs-on: ubuntu-latest
        services:
          postgres:
            image: postgres:16-alpine
            env:
              POSTGRES_DB: on_time_test
              POSTGRES_USER: test_user
              POSTGRES_PASSWORD: test_pass
            ports: ["5432:5432"]
        steps:
          - uses: actions/checkout@v4
          - uses: actions/setup-python@v5
            with: { python-version: "3.13" }
          - run: pip install -e ".[dev]"
          - run: ruff check .
          - run: mypy .
          - run: pytest --tb=short
    ```
2.  **Branch Protection:** Настроить правило: merge в `main` только после прохождения CI.

---

## 18. 🔵 P3 — Dockerfile
**Проблема:** `docker-compose.yml` ссылается на `Dockerfile`, но файл отсутствует в проекте. Контейнер `backend` не может быть собран.

**Пошаговое внедрение:**
1.  **Создать `Dockerfile`:**
    ```dockerfile
    FROM python:3.13-slim AS base
    WORKDIR /app
    
    # Системные зависимости для psycopg (libpq)
    RUN apt-get update && apt-get install -y --no-install-recommends \
        libpq-dev gcc && rm -rf /var/lib/apt/lists/*
    
    COPY pyproject.toml ./
    RUN pip install --no-cache-dir .
    
    COPY . .
    
    # Запуск миграций и старт сервера
    CMD ["sh", "-c", "alembic upgrade head && uvicorn main:app --host 0.0.0.0 --port 8000"]
    ```
2.  **Multi-stage build (опционально):** Разделить на `builder` (компиляция зависимостей) и `runtime` (только wheel-пакеты) для уменьшения размера образа.
3.  **`.dockerignore`:** Создать файл, исключающий `.venv/`, `.git/`, `tests/`, `docs/`, `__pycache__/`.

---

# Часть III — QA-находки (аудит от 2026-10-03, ревью Senior QA Engineer)

> Пункты ниже — это баги в текущем работающем коде, пропущенные бизнес-сценарии, и процессные пробелы. Отсортированы: 🐛 Баги → ⚡ Edge Cases → 📋 Процесс.

---

## 19. 🐛 BUG — Email-уведомления отправляют UUID вместо имён
**Файл:** `services/notifications/service.py`, строки 79–80.
**Суть бага:** В `_dispatch_email()` поля `service_name` и `personnel_name` заполняются значениями `booking.service_id` и `booking.personnel_id`, которые являются UUID. Клиент получает email с текстом: *«Ваша услуга: `1578b0e4-3789-4945-...` у мастера `0f58a39d-b9c6-...`»*.
**Severity:** High (видно каждому клиенту при каждом бронировании).

**Исправление:**
```python
# Было:
"service_name": booking.service_id,
"personnel_name": booking.personnel_id,

# Нужно:
offered = self._catalog.get(booking.service_id)    # Резолв UUID → имя
resource = self._personnel.get(booking.personnel_id)
...
"service_name": offered.name,
"personnel_name": resource.name,
```
Зависимость: `NotificationService.__init__()` должен принимать `CatalogService` и `PersonnelService` (или данные нужно передавать через `DomainEvent.data`).

---

## 20. 🐛 BUG — Событие `booking.held` отправляет шаблон `BOOKING_CONFIRMED`
**Файл:** `services/notifications/service.py`, строка 61.
**Суть бага:** Маппинг `"booking.held": EmailTemplate.BOOKING_CONFIRMED` отправляет клиенту email «Ваше бронирование подтверждено» при создании бронирования со статусом `held` (ещё до реального подтверждения). Это вводит клиента в заблуждение.
**Severity:** Medium (некорректный статус в уведомлении).

**Исправление:**
*   Создать отдельный шаблон `EmailTemplate.BOOKING_HELD` с текстом «Бронирование создано, ожидает подтверждения».
*   Или: убрать `"booking.held"` из маппинга — не отправлять email на этапе `held`, только при `confirmed`.

---

## 21. 🐛 BUG — PII (персональные данные) в структурированных логах
**Файлы:** `services/auth/service.py` (строка 62), `services/email/service.py` (строки 50, 52, 68, 70, 87, 89), `services/email/smtp.py` (строка 53).
**Суть:** `email` пользователя логируется как поле structured-лога в 8+ местах (`log.info("user.registered", email=data.email)`, `log.info("Email sent", to_email=...)` и т.д.). При использовании JSON-логов (продакшен) эти данные индексируются поисковыми системами (ELK, Loki) и могут нарушать GDPR / принцип минимизации PII.
**Severity:** Medium (compliance risk).

**Исправление:**
*   Заменить `email=data.email` на `email_hash=hashlib.sha256(data.email.encode()).hexdigest()[:12]` для корреляции без раскрытия PII.
*   Или: логировать только `user_id`, без email.

---

## 22. ⚡ EDGE CASE — Нет TTL для статуса `held` (протухшие бронирования)
**Проблема:** Когда клиент создаёт бронирование (`POST /bookings`), оно переходит в статус `held` и блокирует слот через `EXCLUDE USING gist`. Если клиент **никогда не подтвердит** — слот заблокирован **навсегда**. Другие клиенты получат 409 Conflict на этот слот.
**Severity:** Critical (блокирует доступность в продакшене).

**Пошаговое внедрение:**
1.  **БД:** Добавить колонку `held_until` (`TIMESTAMPTZ`, nullable) в таблицу `bookings`.
2.  **BookingService.create():** При создании задавать `held_until = now() + 15 минут`.
3.  **Cron Task:** Каждую минуту выбирать записи `WHERE status = 'held' AND held_until < now()` и переводить в `cancelled`. Можно реализовать совместно с APScheduler из п.1.
4.  **AvailabilityService:** Убедиться, что `held` бронирования с истёкшим TTL не блокируют слоты.
5.  **API-ответ:** При создании бронирования возвращать `held_until` клиенту, чтобы фронтенд показывал таймер.

---

## 23. ⚡ EDGE CASE — Отсутствует статус `no_show` в state machine
**Проблема:** `BookingStatus` (`services/bookings/models.py`) содержит только `held`, `confirmed`, `cancelled`, `completed`. Нет статуса `no_show` (клиент не явился). Это критично для:
*   Аналитики (конверсия записей в визиты).
*   Финансов (штрафы за неявку, возвраты бизнесу).
*   Повторных бронирований (пометка ненадёжных клиентов).

**Пошаговое внедрение:**
1.  **Модель:** Добавить `NO_SHOW = "no_show"` в `BookingStatus`.
2.  **State Machine:** Разрешить переход `confirmed → no_show`.
3.  **БД:** Обновить `ck_bookings_status` CHECK constraint: `status IN ('held','confirmed','cancelled','completed','no_show')`.
4.  **EXCLUDE constraint:** Добавить `no_show` в список статусов, которые **не** блокируют слот (аналогично `cancelled` и `completed`).
5.  **Аналитика (п.11):** Учитывать `no_show` в `BookingsAnalyticsResponse.no_show_bookings`.

---

## 24. ⚡ EDGE CASE — Хардкод шага слотов 30 минут
**Файл:** `services/availability/service.py`, строки 78 и 93.
**Проблема:** `current += timedelta(minutes=30)` — шаг генерации слотов зашит хардкодом. Если услуга длится 15 минут, между слотами всё равно 30-минутный интервал. Для услуги на 20 минут — теряется 33% потенциальных слотов.
**Severity:** Medium (потеря потенциальных бронирований).

**Исправление:**
*   Вычислять шаг как `min(service.duration_minutes, 30)` или сделать шаг настраиваемым на уровне организации.
*   Передавать `slot_step` в `_resource_slots_batched()` вместо хардкода.

---

## 25. ⚡ EDGE CASE — Timezone организации не используется в Availability
**Файл:** `services/availability/service.py`, строки 65–66.
**Проблема:** `datetime.combine(day, personnel.work_start, timezone.utc)` — рабочие часы мастера всегда интерпретируются как UTC, хотя организация хранит `timezone` (например, `"Europe/Kyiv"`). Если мастер работает с 09:00 до 17:00 по Киеву (UTC+3), слоты будут генерироваться с 09:00 до 17:00 UTC — то есть с 12:00 до 20:00 по Киеву.
**Severity:** High (неправильные слоты для не-UTC организаций).

**Исправление:**
1.  В `AvailabilityService.slots()` получить timezone организации: `org = self.catalog.get(service_id)` → `org_tz = ZoneInfo(org.timezone)`.
2.  Заменить `timezone.utc` на `org_tz` при `datetime.combine()`.
3.  Добавить `zoneinfo` (стандартная библиотека Python 3.9+).
4.  **Тесты:** Написать тест-кейс с организацией в `America/New_York` — проверить, что слоты соответствуют локальному времени.

---

## 26. ⚡ EDGE CASE — Валидация паролей: только min_length=8
**Файл:** `services/auth/models.py`, строка 11.
**Проблема:** `password: str = Field(..., min_length=8)` — единственное ограничение. Пароль `"aaaaaaaa"` или `"12345678"` будет принят. Нет проверки на цифры, спецсимволы, заглавные буквы.
**Severity:** Medium (security weakness).

**Исправление:**
```python
from pydantic import field_validator
import re

class UserCreate(BaseModel):
    password: str = Field(..., min_length=8)
    
    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        if not re.search(r"[A-Z]", v):
            raise ValueError("Password must contain at least one uppercase letter")
        if not re.search(r"[a-z]", v):
            raise ValueError("Password must contain at least one lowercase letter")
        if not re.search(r"\d", v):
            raise ValueError("Password must contain at least one digit")
        return v
```

---

## 27. ⚡ EDGE CASE — Expired tokens никогда не удаляются (memory leak)
**Таблицы:** `refresh_tokens`, `password_reset_tokens`.
**Проблема:** Токены с `expires_at < now()` и `revoked = true` / `used = true` **никогда не чистятся**. Эти таблицы будут расти бесконечно. При активном использовании (1000 логинов/день × 7 дней жизни токена) через год — 365K мёртвых записей.
**Severity:** Low (пока), Medium (через 6+ месяцев).

**Пошаговое внедрение:**
1.  **Cron Task:** Добавить задачу `cleanup_expired_tokens` (можно объединить с APScheduler из п.1):
    ```python
    DELETE FROM refresh_tokens 
    WHERE revoked = true OR expires_at < now() - interval '1 day';
    
    DELETE FROM password_reset_tokens 
    WHERE used = true OR expires_at < now() - interval '1 day';
    ```
2.  **Частота:** Раз в сутки (ночью).

---

## 28. ⚡ EDGE CASE — Health Check не проверяет зависимости
**Файл:** `api/v1/health.py`.
**Проблема:** Эндпоинт `GET /health` возвращает `{"status": "ok"}` всегда, даже если PostgreSQL упал или SMTP недоступен. `docker-compose.yml` использует этот эндпоинт для healthcheck контейнера — при падении БД контейнер будет считаться здоровым.
**Severity:** Medium (мониторинг не работает).

**Исправление:**
```python
@router.get("/health")
def health(request: Request) -> dict:
    # Deep health check
    try:
        # Проверка БД — выполнить SELECT 1
        db_ok = request.app.state.services["organizations"] is not None
    except Exception:
        db_ok = False
    
    status = "ok" if db_ok else "degraded"
    return {
        "status": status,
        "timestamp": datetime.now(UTC).isoformat(),
        "checks": {"database": "ok" if db_ok else "unreachable"},
    }
```
Добавить SQL-проверку через `SessionFactory` (`SELECT 1`) для реальной валидации соединения.

---

## 29. 📋 ПРОЦЕСС — Критерии приёмки (Definition of Done) для каждого пункта
**Проблема:** Все 28 пунктов плана описывают **что делать**, но ни один не описывает **как проверить, что сделано правильно**. Без чётких acceptance criteria невозможно: (а) определить, когда фича «готова», (б) писать тесты, (в) проводить code review.

**Пошаговое внедрение:**
Для каждого пункта плана добавить блок `Критерии приёмки` (DoD). Пример для п.22 (TTL для held):

> **Критерии приёмки (п.22 — TTL для held):**
> - [ ] Бронирование со статусом `held` автоматически отменяется через 15 минут.
> - [ ] Отменённое held-бронирование не блокирует слот — другой клиент может забронировать это время.
> - [ ] API-ответ на `POST /bookings` содержит поле `held_until` с ISO 8601 timestamp.
> - [ ] Unit-тест: создать held-бронирование, подождать > TTL, убедиться что статус = `cancelled`.
> - [ ] Integration-тест: создать held, дождаться отмены, забронировать тот же слот другим клиентом — 201 OK.

**Рекомендация:** Добавить аналогичные чеклисты ко всем пунктам Части I и II при начале работы над каждым пунктом (не обязательно все сразу).
