# План реализации MVP: OnTime Backend

> **Ревизия от 2026-10-03.** План переписан в пошаговый формат по результатам сверки с кодом. Предыдущая версия (29 пунктов) содержала фактические неточности и пропускала ряд P0-проблем безопасности — всё учтено ниже.

## Как пользоваться планом

- Шаги выполняются **строго по порядку фаз**. Внутри фазы порядок тоже важен — у шагов указаны зависимости.
- **Один шаг = одна ветка / один PR.** Шаг считается завершённым, только когда отмечены все пункты «Готово, когда».
- Каждый шаг, меняющий схему БД, сопровождается **Alembic-миграцией с рабочим** `downgrade()`.
- Каждый шаг, меняющий поведение, сопровождается **тестами** (инфраструктура тестов создаётся в шаге 0.3 — поэтому фаза 0 идёт первой).
- Перед началом фазы 5 нужно закрыть **открытые бизнес-вопросы** из [Приложения A](#приложение-a--открытые-бизнес-вопросы). Шаги, зависящие от ответа, помечены `❓A.N`.



## Обзор фаз


| Фаза | Цель                                                | Шаги     |
| ---- | --------------------------------------------------- | -------- |
| 0    | Фундамент: конфиг, зависимости, тесты, CI           | 0.1–0.5  |
| 1    | Безопасность (P0): auth, модель пользователей, RBAC | 1.1–1.8  |
| 2    | Корректность бронирования                           | 2.1–2.9  |
| 3    | Надёжность: outbox, фоновые задачи, уведомления     | 3.1–3.6  |
| 4    | Управление ресурсами: PATCH, DELETE, поиск          | 4.1–4.6  |
| 5    | Бизнес-фичи: биллинг, платежи, интеграции, AI       | 5.1–5.10 |


Уже сделано и из плана исключено: `Dockerfile` (multi-stage, non-root) и `.dockerignore` существуют.

---



# Фаза 0 — Фундамент



## Шаг 0.1 — Единый источник зависимостей

**Проблема:** зависимости объявлены дважды — непиннутые в `pyproject.toml` и пиннутые в `requirements.txt`/`requirements-dev.txt`. Docker собирается по одному, CI будет ставить другое.

**Действия:**

1. Выбрать один источник: `pyproject.toml` + lock-файл (`uv lock`, рекомендовано) **или** только `requirements*.txt`.
2. Добавить в зависимости `pydantic-settings` (нужен в 0.2).
3. В dev-зависимостях заменить `pytest-anyio` на `pytest-asyncio` (в `pyproject.toml` уже стоит `asyncio_mode = "auto"`, но плагина нет) или убрать `asyncio_mode`.
4. Добавить `pytest-cov` и `testcontainers[postgres]` в dev.
5. Обновить `Dockerfile` на установку из выбранного источника.

**Готово, когда:**

- [x] Есть ровно один файл, задающий версии зависимостей, и lock.
- [x] `docker compose build backend` и локальная установка дают одинаковые версии.
- [x] `pytest` запускается без предупреждения про неизвестную опцию `asyncio_mode`.



## Шаг 0.2 — Централизованная конфигурация (`core/config.py`)

**Проблема:** `os.environ.get()` разбросан по `services/auth/security.py`, `services/email/smtp.py`, `main.py`, `database/engine.py`, `api/v1/auth.py`. `SECRET_KEY` имеет дефолт `"change-me-in-production"` в коде **и** `on-time-production-secret-change-in-env` в `docker-compose.yml`.

**Действия:**

1. Создать `core/config.py` на `pydantic-settings`:
  ```python
    from pydantic import Field
    from pydantic_settings import BaseSettings, SettingsConfigDict


    class Settings(BaseSettings):
        model_config = SettingsConfigDict(env_file=".env", extra="ignore")

        app_env: str = "development"
        database_url: str
        secret_key: str = Field(min_length=32)  # без дефолта — старт упадёт
        jwt_algorithm: str = "HS256"
        access_token_expire_minutes: int = 30
        refresh_token_expire_days: int = 7
        cors_origins: list[str] = []  # никаких "*" по умолчанию
        frontend_url: str = "http://localhost:3000"

        smtp_host: str = "localhost"
        smtp_port: int = 1025
        smtp_username: str = ""
        smtp_password: str = ""
        smtp_from_email: str = "noreply@ontime.app"
        smtp_use_tls: bool = False
        smtp_use_ssl: bool = False
        smtp_timeout: int = 10


    settings = Settings()
  ```
2. Заменить все `os.environ.get()` / `os.getenv()` на `settings.*`. Проверка: `rg "os\.(environ|getenv)"` не находит ничего, кроме `core/config.py` и `alembic/env.py`.
3. Убрать дефолт `SECRET_KEY` из `docker-compose.yml` (`SECRET_KEY: ${SECRET_KEY:?SECRET_KEY is required}`).
4. **CORS:** `allow_origins=["*"]` вместе с `allow_credentials=True` — небезопасная комбинация. Использовать явный список `settings.cors_origins`; в dev — `http://localhost:3000`.
5. Обновить `.env.example`: `SECRET_KEY=`, `JWT_ALGORITHM=HS256`, `FRONTEND_URL=`, `CORS_ORIGINS=http://localhost:3000`.

**Готово, когда:**

- [x] Приложение не стартует без `SECRET_KEY` (и с ключом короче 32 символов) — понятная ошибка при запуске.
- [x] В коде нет строки `change-me-in-production`, в `docker-compose.yml` нет дефолтного секрета.
- [x] CORS не отдаёт `Access-Control-Allow-Origin: *`.



## Шаг 0.3 — Тестовая инфраструктура

**Проблема:** 2 тестовых файла, 12 тестов. Для пошаговой работы нужна сетка безопасности до любых изменений.

**Важно:** тестовая БД — **только PostgreSQL**. SQLite не поддерживает `EXCLUDE USING gist`, `btree_gist` и `JSONB`, на которых держится логика бронирования.

**Действия:**

1. `tests/conftest.py`:
  - фикстура PostgreSQL через `testcontainers` (или отдельная БД `on_time_test` из `docker-compose`);
    - прогон `alembic upgrade head` один раз на сессию;
    - изоляция тестов: `TRUNCATE ... CASCADE` после каждого теста;
    - `TestClient(create_app())`;
    - фабрики seed-данных: организация, услуга, мастер (с рабочими часами), клиент, пользователь + токен.
2. Подменить `SmtpEmailSender` фейковым sender'ом, собирающим письма в список.
3. Написать **характеризационные тесты** текущего поведения бронирования (создание, конфликт 409, переходы статусов, reschedule) — они будут ловить регрессии в фазах 1–2.

**Готово, когда:**

- [x] `pytest` на чистой машине поднимает БД, мигрирует и проходит.
- [x] Есть `tests/test_bookings.py` с покрытием create / transition / reschedule / conflict.



## Шаг 0.4 — Линтеры и типизация в рабочем состоянии

**Проблема:** `mypy` настроен в `strict = true`, но код этому не соответствует — CI с `mypy .` будет красным с первого дня.

**Действия:**

1. Прогнать `ruff check .` и исправить ошибки (или зафиксировать baseline).
2. Для `mypy`: либо снизить строгость до достижимой (`strict = false` + `disallow_untyped_defs = true` для `services/`), либо добавить per-module `ignore_errors` для legacy и ужесточать постепенно.

**Готово, когда:**

- [x] `ruff check .` и `mypy .` проходят локально с нулём ошибок.



## Шаг 0.5 — CI (GitHub Actions)

**Зависит от:** 0.1–0.4.

**Действия:**

1. `.github/workflows/ci.yml`: checkout → setup Python 3.13 → установка из lock → `ruff check .` → `mypy .` → `pytest --cov --cov-fail-under=<текущее значение>`.
2. Postgres — через `services: postgres:16-alpine` (тогда расширение `btree_gist` создаётся миграцией) или через testcontainers.
3. Отдельная job: `alembic upgrade head && alembic downgrade base && alembic upgrade head` — проверка обратимости миграций.
4. Branch protection на `main`: merge только при зелёном CI.

**Готово, когда:**

- [x] PR без зелёного CI нельзя смержить.
- [x] Порог покрытия поднимается в каждой фазе; цель MVP — **≥ 60%**.

---



# Фаза 1 — Безопасность (P0)



## Шаг 1.1 — Исправить JWT

**Файлы:** `services/auth/security.py`, `api/dependencies.py`, `api/v1/auth.py`.

**Проблемы:**

- `decode_token()` не проверяет поле `type` → **refresh-токен (7 дней) принимается как access-токен**.
- `get_current_user()` не проверяет `is_active`.
- Невалидный токен → `ValidationError` → **422** вместо **401**.
- Невалидный UUID в `sub` → `ValueError` → 500.
- `api/v1/auth.py::get_current_user` дублирует логику из `api/dependencies.py`.
- `python-jose` фактически не поддерживается и имеет известные CVE.

**Действия:**

1. Заменить `python-jose` на `PyJWT`.
2. `decode_token(token, expected_type: Literal["access", "refresh"])` — проверять `type`, `exp`, `sub`.
3. Ввести доменное `AuthenticationError` → handler в `main.py` возвращает **401** с заголовком `WWW-Authenticate: Bearer`.
4. `get_current_user` (dependency) проверяет `is_active`; эндпоинт `/auth/me` использует dependency, а не свою копию.
5. Возвращать из dependency объект `CurrentUser` с `id`, `organization_id`, `role`, `customer_id`, `personnel_id` (поля появятся в 1.3).

**Готово, когда:**

- [x] Тест: refresh-токен в `Authorization: Bearer` → 401.
- [x] Тест: деактивированный пользователь с валидным access-токеном → 401.
- [x] Тест: мусорный токен / токен с невалидным `sub` → 401 (не 422 и не 500).



## Шаг 1.2 — Refresh-токены и logout

**Файлы:** `services/auth/service.py`, `database/repositories/user.py`, `api/v1/auth.py`.

**Проблемы:** `refresh()` вызывает `revoke_user_tokens()` — каждый refresh разлогинивает **все устройства**. Нет reuse detection. Logout (`DELETE /auth/sessions/current`) — заглушка 501.

**Действия:**

1. При refresh отзывать **только использованный** токен (ротация).
2. Reuse detection: если пришёл уже отозванный refresh-токен — отозвать все токены пользователя (признак кражи).
3. Реализовать `DELETE /auth/sessions/current` — принимает refresh-токен в теле, отзывает его.
4. Добавить `POST /auth/sessions/revoke-all` (logout everywhere) — опционально.

**Готово, когда:**

- [x] Тест: два устройства, refresh на одном не ломает второе.
- [x] Тест: повторное использование старого refresh-токена → 401 и все сессии отозваны.
- [x] Тест: после logout refresh-токен не работает.



## Шаг 1.3 — Модель пользователей: связь с клиентами и мастерами

**Проблема:** миграция `b23d5e7f12a4` удалила старую таблицу `users` (`DROP TABLE ... CASCADE`), в которой были `customer_id` и `personnel_id`. Сейчас:

- `users.organization_id NOT NULL` — клиент маркетплейса не может зарегистрироваться без организации;
- пользователь не связан ни с `customer_profiles`, ни с `personnel` → невозможно «мои бронирования» для клиента и мастера;
- побочный эффект `CASCADE`: потерян FK `audit_log.actor_user_id → users.id`.

**Действия (миграция):**

1. `users.organization_id` → `NULLABLE`. CHECK: `role = 'customer' OR organization_id IS NOT NULL`.
2. Добавить `users.customer_id` (FK `customer_profiles.id`, `UNIQUE`, `ON DELETE SET NULL`) и `users.personnel_id` (FK `personnel.id`, `UNIQUE`, `ON DELETE SET NULL`).
3. CHECK: `role <> 'customer' OR customer_id IS NOT NULL`; `role <> 'staff' OR personnel_id IS NOT NULL` (если каждый staff — мастер; ❓A.1).
4. Восстановить FK `audit_log.actor_user_id → users.id ON DELETE SET NULL`.
5. Удалить мёртвые таблицы из первой миграции: `sessions`, `sms_challenges`, `sms_outbox` (если SMS-OTP не планируется в MVP).
6. Обновить `UserRow`, `UserResponse`, `UserStore`.

**Готово, когда:**

- [x] `alembic upgrade head` / `downgrade -1` работают.
- [x] ORM-модели совпадают со схемой: `alembic check` (или autogenerate) не находит различий.



## Шаг 1.4 — Клиенты и мультитенантность

**Проблема:** `customer_profiles` — глобальная таблица без `organization_id`. `GET /customers` отдаёт **всех клиентов платформы любому** (утечка PII). `phone` уникален глобально — импорт клиентов (5.8) будет конфликтовать между бизнесами.

**Решение (❓A.2, рекомендовано):** разделить «человека» и «клиента бизнеса»:

- `customer_profiles` — глобальный профиль (привязан к `users` при самостоятельной регистрации);
- новая таблица `organization_customers` (`organization_id`, `customer_id`, `notes`, `created_at`, PK по паре) — клиентская база конкретного бизнеса.

**Действия:**

1. Миграция `organization_customers`; заполнить её из существующих `bookings` (`DISTINCT organization_id, customer_id`).
2. Нормализация телефона в E.164 (`phonenumbers`) в `CustomerCreate`.
3. `GET /customers` — только в рамках организации текущего пользователя (через `organization_customers`).
4. При создании брони — автоматически upsert в `organization_customers`.

**Готово, когда:**

- [x] Тест: admin организации A не видит клиентов организации B.
- [x] Тест: `+380 50 123 45 67` и `380501234567` — один и тот же клиент.



## Шаг 1.5 — Онбординг и закрытие privilege escalation в регистрации

**Проблема (P0):** `UserCreate` принимает от клиента `role` и `organization_id` → **любой может зарегистрироваться как** `admin` **любой организации**. При этом `POST /organizations` открыт без авторизации, а после шага 1.6 закроется — возникает проблема «курицы и яйца»: кто создаёт первую организацию.

**Действия:**

1. Убрать `role` и `organization_id` из публичной `UserCreate`.
2. `POST /auth/register/business` — в **одной транзакции** создаёт организацию + пользователя `admin` (имя, timezone, email, пароль).
3. `POST /auth/register/customer` — создаёт `customer_profile` + пользователя `customer` (`organization_id = NULL`).
4. Staff — только по приглашению: `POST /organizations/{id}/invitations` (admin) → письмо со ссылкой → `POST /auth/accept-invitation` (задаёт пароль, привязывает к `personnel_id`). Таблица `invitations` (`token_hash`, `email`, `role`, `personnel_id`, `expires_at`, `accepted_at`).
5. `POST /organizations` убрать из публичного API (создание только через 1.5.2).

**Готово, когда:**

- [x] Тест: попытка передать `role=admin` в регистрации игнорируется / даёт 422.
- [x] Тест: невозможно получить доступ к чужой организации через регистрацию.
- [x] Тест: приглашённый мастер после принятия инвайта видит свою организацию.



## Шаг 1.6 — RBAC и tenant-scope на всех эндпоинтах

**Зависит от:** 1.1, 1.3, 1.5.
**Проблема:** ни один бизнес-роутер не использует `get_current_user`. Все `POST` и все `GET` открыты, `organization_id` берётся из query-параметра — можно читать данные любой организации.

**Действия:**

1. `api/guards.py`:
  ```python
    def require_role(*roles: str):
        def guard(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
            if user.role not in roles:
                raise HTTPException(403, "Insufficient permissions")
            return user
        return guard
  ```
2. **Tenant-scope:** для `admin`/`staff` `organization_id` берётся **из токена**, а не из query. Query-параметр `organization_id` в list-эндпоинтах удалить (для staff/admin) — это устраняет целый класс IDOR.
3. Для эндпоинтов по ID (`GET /bookings/{id}` и т.п.) — проверять, что ресурс принадлежит организации пользователя; при несовпадении — **404** (не 403, чтобы не раскрывать существование).
4. Матрица доступа (зафиксировать в `docs/api.md`):


| Ресурс                                                           | Публично | customer                 | staff                        | admin                   |
| ---------------------------------------------------------------- | -------- | ------------------------ | ---------------------------- | ----------------------- |
| `GET /services`, `GET /personnel`, `GET /availability` (витрина) | ✅        | ✅                        | ✅                            | ✅                       |
| `POST /bookings`                                                 | —        | свои                     | для клиентов своей орг.      | для клиентов своей орг. |
| `GET /bookings`                                                  | —        | только свои              | свои (как мастер)            | вся организация         |
| Переходы статусов брони                                          | —        | только `cancelled` своих | `completed`, `no_show` своих | все                     |
| CRUD services / personnel                                        | —        | —                        | —                            | ✅                       |
| `GET /customers`                                                 | —        | —                        | клиенты своей орг.           | клиенты своей орг.      |
| analytics, billing, audit, notifications                         | —        | —                        | —                            | ✅                       |


1. `POST /billing/system/process-overdue` — удалить из публичного API (станет фоновой задачей в 3.2).

**Готово, когда:**

- [x] Тест-матрица: каждый эндпоинт × каждая роль × «своя/чужая организация» — ожидаемый код ответа.
- [x] Без токена доступны только эндпоинты из колонки «Публично» и `/auth/*`, `/health`.



## Шаг 1.7 — Пароли

**Файлы:** `services/auth/models.py`, `services/auth/security.py`.

**Проблемы:**

- `bcrypt==5.0.0` бросает `ValueError` на паролях длиннее 72 байт → сейчас это **500**.
- Только `min_length=8`; `PasswordReset.new_password` вообще не проверяется отдельно.

**Действия:**

1. Общий валидатор пароля для регистрации, `PasswordReset` и будущего `PATCH /auth/me`:
  - длина 10–72 **байт** в UTF-8 (`len(v.encode()) <= 72`);
    - без требований «заглавная + цифра» (NIST SP 800-63B их не рекомендует);
    - отказ для паролей из списка самых популярных/утёкших (локальный top-10k или k-anonymity API HIBP).
2. Email — тип `EmailStr` (требует `email-validator`), нормализация в lowercase.

**Готово, когда:**

- [x] Тест: пароль 100 символов → 422, не 500.
- [x] Тест: `12345678901` → 422.
- [x] Тест: `User@Mail.com` и `user@mail.com` — один аккаунт.



## Шаг 1.8 — Rate limiting

**Действия:**

1. `slowapi`: `Limiter(key_func=..., default_limits=["100/minute"], storage_uri=...)` + `SlowAPIMiddleware` + регистрация `RateLimitExceeded` handler. Глобальный лимит задаётся через `default_limits`, а не декоратором.
2. Эндпоинты с декоратором `@limiter.limit` **обязаны** принимать `request: Request`.
3. Лимиты: `/auth/login` — 5/мин на IP **и** 10/час на email; `/auth/forgot-password` — 3/мин; `/auth/register/`* — 10/мин.
4. За reverse-proxy `get_remote_address` вернёт IP прокси — использовать `X-Forwarded-For` только от доверенного прокси (`uvicorn --proxy-headers --forwarded-allow-ips`).
5. Хранилище счётчиков: in-memory считает отдельно в каждом воркере → для продакшена Redis (или зафиксировать «1 воркер» до появления Redis).

**Готово, когда:**

- [x] Тест: 6-й логин за минуту → 429 с `Retry-After`.



### Примечания по реализации фазы 1

- **A.1 (staff = мастер):** принято рекомендованное решение — `CHECK (role <> 'staff' OR personnel_id IS NOT NULL)`. Админ без мастера — роль `admin` с `personnel_id = NULL`.
- **Миграция 1.3** удаляет прежних `staff`/`customer` пользователей (их нельзя автоматически привязать к мастеру/профилю; они были созданы через открытый `/auth/register`); `admin` сохраняются. Эти пользователи должны заново пройти онбординг (инвайт / регистрация клиента).
- **Регистрация клиента** с уже существующим номером телефона → `409`: пока телефон не подтверждается (SMS-OTP вне MVP), привязка к существующему профилю позволила бы читать чужую историю броней.
- **Rate limiting:** глобальный лимит реализован зависимостью приложения (`core/rate_limit.py::enforce_default_limit`), а не `default_limits` + `SlowAPIMiddleware`: middleware slowapi ищет `route.endpoint`, которого нет у роутов, обёрнутых `_IncludedRouter` в текущем FastAPI, и молча пропускает все маршруты. Лимиты на конкретных эндпоинтах — декораторы `@limiter.limit`.
- **Матрица доступа** и лимиты зафиксированы в `docs/api.md` (разделы 5 и 6).

---



# Фаза 2 — Корректность бронирования

> **Статус: реализована** (шаги 2.1–2.9, миграция `g78c0d2e56f8`). Принятые допущения по открытым вопросам — ниже; их можно пересмотреть до фазы 5.
>
> - ❓A.3 (отпуск мастера с бронями): создание исключения расписания, оставляющего активные брони вне рабочего окна, отклоняется `409`; бронь нужно предварительно перенести или отменить.
> - ❓A.4 (кто подтверждает `held`): подтверждает администратор (`POST /bookings/{id}/status/confirmed`); TTL удержания — `BOOKING_HOLD_TTL_MINUTES` (по умолчанию 15). На `held` уходит письмо «ожидает подтверждения» (`booking_held`).
> - Пункт 2.6.5 (фоновое истечение `held`) остаётся за шагом 3.2; до него просроченные `held` истекают лениво (при создании/переносе/подтверждении) и не учитываются в доступности. Пункт 2.6.8 — за шагом 5.4.
> - Дополнительно к плану: `PATCH /organizations/{id}/settings` (админ) меняет `slot_step_minutes` и `min_lead_minutes`; `no_show` публикует событие `booking.no_show`.



## Шаг 2.1 — Мелкие баги, дающие 500

1. `uuid.UUID(organization_id)` в `list_all` всех сервисов при невалидной строке → 500. После 1.6 параметр уходит из большинства эндпоинтов; оставшиеся ID в path/query типизировать как `uuid.UUID` в FastAPI (тогда 422 автоматически).
2. `reschedule()` не ловит `ExclusionViolation` из `SqlBookingRepository.reschedule()` → 500 при гонке. Ловить и превращать в `SlotConflictError` (как в `add()`).

**Готово, когда:**

- [x] Тест: невалидный UUID → 422. Тест: параллельный reschedule в один слот → один 200, один 409.



## Шаг 2.2 — Валидация брони: прошлое, неактивные услуги, перенос

**Файлы:** `services/availability/service.py`, `services/bookings/service.py`, `database/repositories/personnel.py`.

**Проблемы:**

- Можно забронировать время в прошлом; `slots()` отдаёт уже прошедшие слоты сегодняшнего дня.
- Флаг `services.active` нигде не проверяется — неактивную услугу можно забронировать.
- `_require_slot_for_reschedule()` проверяет **только пересечения** — не рабочие часы мастера и не выходные. Бронь можно перенести на 03:00 ночи или на воскресенье.
- Нет проверки, что мастер всё ещё оказывает эту услугу (при переносе).

**Действия:**

1. `slots()`: отсекать слоты с `start < now() + min_lead_time` (настройка организации, по умолчанию 0).
2. `CatalogService` / `eligible()`: неактивная услуга → `ValidationError` при брони, пустой список слотов.
3. Переписать перенос через ту же логику, что и создание: `AvailabilityService.require_slot(..., exclude_booking_id=...)`. Удалить дублирующий `_require_slot_for_reschedule`.

**Готово, когда:**

- [x] Тесты: бронь в прошлом → 422; неактивная услуга → 422; перенос вне рабочих часов → 409.



## Шаг 2.3 — Timezone организации

**Проблема:** `datetime.combine(day, personnel.work_start, timezone.utc)` — рабочие часы трактуются как UTC. Для `Europe/Kyiv` мастер «09:00–17:00» получит слоты 12:00–20:00 по местному времени. Также `require_slot` использует `normalized.date()` в UTC, а границы дня в `get_occupied_intervals` — UTC-сутки.

**Действия:**

1. Валидировать `Organization.timezone` через `zoneinfo.ZoneInfo` при создании.
2. В `AvailabilityService` получить организацию (через `OrganizationService`, а не `CatalogService` — тот возвращает услугу) → `tz = ZoneInfo(org.timezone)`.
3. Строить `work_start`/`work_end` и границы дня в `tz`, затем переводить в UTC.
4. `require_slot`: дату брать как `start.astimezone(tz).date()`.
5. В API-ответе слотов отдавать время с offset организации.

**Готово, когда:**

- [x] Тест: организация в `America/New_York`, мастер 09:00–17:00 → первый слот `13:00Z` (летом) / `14:00Z` (зимой).
- [x] Тест на день перехода DST — нет дубликатов и пропусков слотов.



## Шаг 2.4 — Шаг слотов

**Проблема:** `current += timedelta(minutes=30)` захардкожено в двух местах.

**Действия:** поле `organizations.slot_step_minutes` (по умолчанию 15, CHECK `IN (5,10,15,20,30,60)`), передавать в `_resource_slots_batched`. Удалить fallback `_resource_slots` (per-slot запросы), если batched-путь всегда доступен.

**Готово, когда:**

- [x] Тест: шаг 15 минут, услуга 20 минут → слоты 09:00, 09:15, 09:30…



## Шаг 2.5 — Рабочие часы и исключения расписания

**Проблема:**

- Рабочие часы создаются только при `POST /personnel` (Пн–Пт, одинаковое время). Изменить их нельзя; `DELETE /personnel/{id}/working-hours/{id}` — заглушка.
- Таблица `schedule_exceptions` есть, но API нет и `eligible()`/`slots()` её **не учитывают** — мастер в отпуске показывается доступным.

**Действия:**

1. `PUT /personnel/{id}/working-hours` — заменить недельное расписание целиком (список `{weekday, work_start, work_end}`); `DELETE /personnel/{id}/working-hours/{id}`.
2. `POST/GET/DELETE /personnel/{id}/schedule-exceptions`.
3. В `SqlPersonnelRepository.eligible()` одним запросом подтягивать исключения на `day`: `unavailable = true` → исключить мастера; заданы `work_start/work_end` → использовать их вместо `working_hours`.
4. Решить, что делать с существующими бронями при создании исключения (❓A.3): запретить создание при наличии активных броней или отменять с уведомлением.

**Готово, когда:**

- [x] Тест: мастер с исключением `unavailable` не появляется в слотах этого дня.
- [x] Тест: изменённые часы на день применяются.



## Шаг 2.6 — Флоу `held` → `confirmed` и TTL

**Зависит от:** ❓A.4 (кто и когда подтверждает бронь).
**Проблема:** `held` без срока жизни блокирует слот навсегда (`EXCLUDE` учитывает `held`).

**Важно:** `EXCLUDE`-констрейнт имеет статичный `WHERE status IN ('held','confirmed')`; `now()` в предикат констрейнта добавить нельзя. Поэтому просроченный `held` перестаёт блокировать слот **только после того, как его статус реально изменён**.

**Действия:**

1. Миграция: `bookings.held_until TIMESTAMPTZ NULL`; CHECK `status <> 'held' OR held_until IS NOT NULL`.
2. `create()`: `held_until = now() + settings.booking_hold_ttl` (по умолчанию 15 мин).
3. Новый статус `expired` (отличать от отмены клиентом в аналитике) → обновить `ck_bookings_status` и `BookingStatus`.
4. **Ленивое истечение:** в транзакции `create()`/`reschedule()` перед вставкой — `UPDATE bookings SET status='expired' WHERE personnel_id=:p AND status='held' AND held_until < now() AND tstzrange(starts_at, ends_at) && :range`. Это гарантирует, что протухший hold никогда не мешает новой брони, даже если фоновая задача отстаёт.
5. **Фоновое истечение:** задача раз в минуту (появится в 3.2) переводит все протухшие `held` в `expired` и публикует `booking.expired`.
6. `availability` / `is_occupied`: дополнительно игнорировать `held` с `held_until < now()`.
7. Отдавать `held_until` в ответе `POST /bookings`.
8. Для «оплаты потом» (5.4) бронь подтверждается сразу после успешного SetupIntent — согласовать с ❓A.4.

**Готово, когда:**

- [x] Тест: held с истёкшим `held_until` не мешает другому клиенту забронировать слот (201) — без запуска фоновой задачи.
- [x] Тест: `confirm` протухшего held → 409.



## Шаг 2.7 — Статус `no_show` и временные ограничения переходов

**Проблема:** нет `no_show`; `completed` можно поставить до начала услуги.

**Действия:**

1. `BookingStatus.NO_SHOW`, переход `confirmed → no_show`; обновить `ck_bookings_status`. `EXCLUDE` менять не нужно — блокируют только `held`/`confirmed`.
2. `completed` и `no_show` разрешены только при `now() >= starts_at`.
3. Таблица переходов — единый источник в `services/bookings/models.py` (сейчас словарь внутри `transition()`).

**Готово, когда:**

- [x] Тест: `completed` до начала → 409; `no_show` после начала → 200.



## Шаг 2.8 — Отмена брони

**Действия:**

1. `DELETE /bookings/{id}` → `transition(CANCELLED)` (бронь не удаляется физически). Лучше явный `POST /bookings/{id}/cancel` с `reason`; `DELETE` оставить алиасом.
2. Поля `cancelled_at`, `cancelled_by` (`customer`/`business`/`system`), `cancellation_reason`.
3. Правила по времени и деньгам — в 5.4 (❓A.5).

**Готово, когда:**

- [x] Тест: отмена освобождает слот; публикуется `booking.cancelled`.



## Шаг 2.9 — Уведомления: корректные данные

**Файл:** `services/notifications/service.py`.

**Проблемы:**

- `service_name` и `personnel_name` заполняются UUID (`booking.service_id`, `booking.personnel_id`).
- `booking.held` отправляет шаблон `BOOKING_CONFIRMED` («подтверждено» до подтверждения).
- Время в письме — `%H:%M UTC`, а не местное время организации.
- `EmailService` подставляет значения через `str.replace` **без HTML-экранирования** — имя клиента вида `<a href=...>` попадёт в письмо как HTML.

**Действия:**

1. Передать `CatalogService`, `PersonnelService`, `OrganizationService` в `NotificationService`; резолвить имена.
2. Шаблон `BOOKING_HELD` («ожидает подтверждения») или не слать письмо на `held` (❓A.4).
3. Форматировать время в timezone организации.
4. Перейти на Jinja2 с `autoescape=True` (или `html.escape` для каждого значения).

**Готово, когда:**

- [x] Тест: письмо содержит имя услуги и мастера, локальное время, экранированное имя клиента.

---



# Фаза 3 — Надёжность и фоновые процессы

> **Статус: реализовано** (миграция `h89d1e3f67a9`, пакет `workers/`, `container.py`, тесты `tests/test_reliability.py`). Отличия от плана — в конце фазы.



## Шаг 3.1 — Outbox relay

**Проблема:** `domain_outbox` пишется атомарно с бронью, но **никто его не читает** — `published_at` всегда `NULL`. События идут через синхронный in-process `EventBus` после коммита:

- исключение в `integrations.handle` или `audit.handle` → клиент получает **500, хотя бронь создана**, и следующие обработчики не выполняются;
- при падении процесса между коммитом и `publish()` событие теряется.

Без надёжной доставки нельзя строить Stripe, Google Calendar и мессенджеры.

**Действия:**

1. Убрать `self.events.publish(...)` из `BookingService` — источником событий становится только outbox.
2. Добавить в `domain_outbox`: `attempts INT DEFAULT 0`, `last_error TEXT`, `next_attempt_at TIMESTAMPTZ`.
3. Relay-воркер (`workers/outbox_relay.py`): цикл `SELECT ... WHERE published_at IS NULL AND next_attempt_at <= now() ORDER BY occurred_at LIMIT 100 FOR UPDATE SKIP LOCKED` → вызвать обработчики → `published_at = now()`; при ошибке — exponential backoff, после N попыток — dead-letter (статус/лог + алерт).
4. Обработчики обязаны быть **идемпотентными** (повторная доставка возможна): ключ идемпотентности = `outbox.id`.
5. Писать в outbox и события не-бронирований, которые нужны интеграциям (`organization.deleted`, `user.registered` для welcome-письма).

**Готово, когда:**

- [x] Тест: обработчик падает → API всё равно 201, событие доставляется при следующей попытке.
- [x] Тест: двойной запуск relay не дублирует отправку.



## Шаг 3.2 — Отдельный процесс фоновых задач

**Проблема:** в плане 5+ периодических задач (истечение held, напоминания, комиссия за 5 часов, биллинг, очистка токенов). APScheduler внутри `uvicorn` при нескольких воркерах/репликах запустит каждую задачу **N раз** — для списаний это двойное списание денег.

**Действия:**

1. Отдельный процесс `worker` (новый сервис в `docker-compose.yml`, та же кодовая база): outbox relay (3.1) + scheduler.
2. Scheduler: APScheduler в этом процессе **или** ARQ (требует Redis). Каждая задача берёт `pg_try_advisory_lock(<job_id>)` — защита при масштабировании воркера.
3. Задачи: `expire_held_bookings` (1 мин), `send_reminders` (5 мин), `cleanup_expired_tokens` (сутки), далее — задачи из фазы 5.
4. Миграции убрать из `CMD` backend-контейнера → отдельный one-shot сервис `migrate` в `docker-compose.yml` (иначе параллельные реплики гоняют миграции одновременно).

**Готово, когда:**

- [x] `docker compose up` поднимает `db`, `migrate`, `backend`, `worker`.
- [x] Тест: две копии задачи одновременно — выполняется одна.



## Шаг 3.3 — Асинхронная отправка email

**Проблема:** SMTP вызывается синхронно в обработчике запроса (`/auth/register`, `/auth/forgot-password`) с таймаутом 10 с — медленный SMTP блокирует ответ и поток.

**Действия:** отправка писем — только через outbox / таблицу `notifications` со статусами `queued → sent | failed` (колонки `channel` и `status` уже есть), с ретраями в воркере. API только ставит в очередь.

**Готово, когда:**

- [x] Тест: недоступный SMTP не влияет на время ответа `/auth/register`; письмо уходит после восстановления SMTP.



## Шаг 3.4 — Напоминания

Шаблон `booking_reminder.html` уже есть, задачи нет. Задача `send_reminders`: брони `confirmed`, начинающиеся через 24 ч (A.6: только 24 ч, 2 ч не нужно), без уже отправленного напоминания (уникальный ключ `booking_id + kind` в `notifications`). Позже здесь же — Viber (5.6).

## Шаг 3.5 — Health checks

**Проблема:** `/health` всегда `ok`, даже при упавшей БД.

**Действия:**

1. `GET /health/live` — процесс жив (без зависимостей).
2. `GET /health/ready` — `SELECT 1` через `SessionFactory` с таймаутом; при ошибке → **503**.
3. `docker-compose` healthcheck → `/health/ready`.

**Готово, когда:**

- [x] Тест: при недоступной БД `/health/ready` → 503, `/health/live` → 200.



## Шаг 3.6 — Гигиена данных и логов

1. **PII в логах:** `email` логируется в `services/auth/service.py`, `services/email/service.py`, `services/email/smtp.py`. Логировать `user_id`; если нужна корреляция по email — `hmac.new(settings.secret_key, email)`, а не голый sha256 (подбирается по словарю).
2. **Очистка токенов:** задача `cleanup_expired_tokens` (3.2):
  ```sql
    DELETE FROM refresh_tokens        WHERE expires_at < now() - interval '1 day' OR revoked;
    DELETE FROM password_reset_tokens WHERE expires_at < now() - interval '1 day' OR used;
  ```
    (если для reuse detection из 1.2 нужно хранить отозванные токены — удалять их только после `expires_at`).
3. **Очистка outbox:** удалять опубликованные события старше 30 дней.



### Что реализовано и чем отличается от плана

- **Outbox (3.1):** события доставляет только `workers` через `OutboxRelay` (`FOR UPDATE SKIP LOCKED`, back-off 10 с → 1 ч, dead-letter в `dead_at` + `ERROR`-лог `outbox.dead_letter` как точка для алерта после `OUTBOX_MAX_ATTEMPTS`). Идемпотентность — по `outbox.id`: он же PK в `audit_log` / `calendar_syncs` и основа `notifications.dedupe_key`. `user.registered` пишется в outbox атомарно с созданием аккаунта. `organization.deleted` **не добавлен**: эндпоинт удаления организации ещё возвращает 501 — событие появится вместе с его реализацией.
- **Воркер (3.2):** свой минимальный планировщик (`workers/scheduler.py`) вместо APScheduler — без новой зависимости; каждая задача берёт `pg_try_advisory_lock`. Relay и очередь писем работают на `SKIP LOCKED` и в блокировке не нуждаются. Сервисы `migrate` (one-shot) и `worker` добавлены в `docker-compose.yml`, миграции убраны из `CMD`.
- **Email (3.3):** письма — строки `notifications` (`channel='email'`, `queued → sent | failed`, ретраи с back-off). Приветствие идёт через событие `user.registered`, сброс пароля и приглашения ставятся в очередь напрямую. После финального статуса `payload` (одноразовая ссылка) стирается.
- **Напоминания (3.4):** только за 24 ч (ответ A.6; список в `REMINDER_LEADS`, второе напоминание добавляется одной строкой). Ключ дедупликации — `booking + lead + время начала`, поэтому перенесённая бронь получает напоминание заново. Напоминание не отправляется, если момент «за 24 ч» уже прошёл больше чем на 30 мин назад (бронь создана в последний момент).
- **Health (3.5):** `/health/live`, `/health/ready` (503 при недоступной БД, таймаут 2 с); `/health` оставлен как алиас `live`. Healthcheck контейнера — `/health/ready`.
- **Гигиена (3.6):** в логах вместо email — `core.privacy.email_fingerprint` (HMAC-SHA256 с `SECRET_KEY`); ошибки SMTP очищаются от адресов. Refresh-токены удаляются только после `expires_at` (+1 сутки) из-за reuse detection из 1.2; использованные reset-токены — сразу. Опубликованные события outbox старше 30 дней удаляются задачей `purge_outbox`.
- **Бонус:** `booking.expired` теперь тоже доставляется (audit / calendar / внутренний журнал).

---



# Фаза 4 — Управление ресурсами

> **Статус: реализовано** (миграция `i90e2f4a78b0`, `database/repositories/{erasure,review,analytics}.py`, `services/{reviews,analytics}/`, тесты `tests/test_resource_management.py`). Отличия от плана — в конце фазы.



## Шаг 4.1 — Исправить FK под удаление организаций

**Проблема:** утверждение «`ON DELETE CASCADE` уже настроен» неверно. `DELETE` организации упадёт при первой же брони:

- составные FK `bookings → services` и `bookings → personnel` объявлены **без** `ondelete` (`NO ACTION`);
- `bookings.customer_id` — `RESTRICT`;
- `payment_transactions.organization_id` и `.booking_id` — `RESTRICT`.

**Действия:**

1. Решить политику хранения финансовых данных (❓A.7). Платёжные записи обычно **нельзя** удалять вместе с организацией (бухгалтерия, споры, налоги).
2. Рекомендуемая схема: удаление организации = **анонимизация + soft-delete** (`organizations.deleted_at`, персональные данные клиентов и мастеров стираются/обезличиваются, финансовые записи остаются), а не физический каскад.
3. Если всё же нужен hard-delete — миграция, пересоздающая FK `bookings` с `ON DELETE CASCADE`, а `payment_transactions` — с переносом в архивную таблицу перед удалением.
4. Удаление должно также: отменить подписку Stripe, отозвать Google-токены, удалить файлы в S3 — это делают обработчики события `organization.deleted` (outbox), не каскад БД.

**Готово, когда:**

- [x] Тест: удаление организации с бронями и платежами проходит по выбранной политике без ошибок FK.



## Шаг 4.2 — PATCH-операции

**Проблема:** во всём API нет ни одного `PUT`/`PATCH`.

**Действия:**

1. `*Update` Pydantic-схемы с опциональными полями; применять через `model_dump(exclude_unset=True)` (чтобы отличать «не передано» от `null`).
2. Эндпоинты: `PATCH /organizations/me` (name, timezone, slot_step_minutes), `PATCH /services/{id}` (name, cost, duration, active), `PATCH /personnel/{id}` (name, bio), `PATCH /customers/{id}`, `PATCH /auth/me` (email — с повторным подтверждением; пароль — со старым паролем + отзыв всех refresh-токенов).
3. Назначение услуг мастеру: `PUT /personnel/{id}/services` (полная замена) и `DELETE /personnel/{id}/services/{service_id}`.
4. Услуги: при изменении `cost`/`duration_minutes` инкрементировать `version`. Исходную цену существующих броней защищает уже имеющийся снимок `bookings.price_amount`; `version` — только метка. Решить, что делать с будущими бронями при изменении длительности (❓A.8) — по умолчанию оставлять как есть.
5. Оптимистичная блокировка: `If-Match`/поле `updated_at` в запросе → 409 при конфликте (опционально для MVP).

**Готово, когда:**

- [x] Тесты на каждый PATCH, включая чужую организацию (404) и частичное обновление.



## Шаг 4.3 — DELETE-операции (10 заглушек)

**Текущие заглушки:** `DELETE /auth/sessions/current` (сделан в 1.2), `DELETE /auth/me`, `DELETE /customers/{id}`, `DELETE /bookings/{id}` (сделан в 2.8), `DELETE /organizations/{id}`, `DELETE /services/{id}`, `DELETE /personnel/{id}`, `.../working-hours/{id}` (2.5), `.../schedule-exceptions/{id}` (2.5), `.../services/{id}` (4.2).

**Действия:**

1. **Soft-delete** (`deleted_at TIMESTAMPTZ`) для `personnel`, `services`, `customer_profiles`, `organizations`:
  - все list/get/eligible-запросы — `WHERE deleted_at IS NULL` (лучше через общий хелпер в `BaseSqlRepository`);
    - частичные уникальные индексы `WHERE deleted_at IS NULL` вместо обычных `UNIQUE` (иначе после удаления клиента нельзя создать нового с тем же телефоном).
2. `DELETE /services/{id}` — soft-delete; будущие брони остаются, новые невозможны.
3. `DELETE /personnel/{id}` — soft-delete; будущие активные брони: запретить удаление (409 со списком) или отменить с уведомлением клиентов (❓A.3).
4. `DELETE /auth/me` — для customer: анонимизация профиля (GDPR «право на удаление») + `is_active = false` + отзыв токенов; для admin — запрет, если он последний admin организации.
5. `DELETE /organizations/{id}` — по политике из 4.1.

**Готово, когда:**

- [x] Ни одного эндпоинта с 501, кроме фазы 5 (billing, analytics).



## Шаг 4.4 — Поиск и фильтрация

**Действия:**

1. `GET /bookings`: `status` (multi), `personnel_id`, `customer_id`, `from`, `to`. Сортировка по `starts_at` — для календаря важнее, чем по `created_at`; курсор пагинации должен соответствовать сортировке.
2. `GET /customers`: `phone` (точное совпадение после нормализации), `q` (имя/фамилия/email).
3. `GET /services`: `active`, `q`.
4. Индексы: для `q` — `pg_trgm` + GIN (иначе `ILIKE '%...%'` = seq scan); для бронирований — проверить, что `ix_bookings_org_start` покрывает фильтр по датам.

**Готово, когда:**

- [x] Тесты на каждый фильтр; `EXPLAIN` на seed из 100k броней использует индексы.



## Шаг 4.5 — Аналитика

**Зависит от:** 1.6, 2.6, 2.7, 4.4.
**Проблема:** 3 эндпоинта в `api/v1/analytics.py` — 501.

**Действия:**

1. `services/analytics/service.py` + `database/repositories/analytics.py`.
2. `get_dashboard` — брони сегодня (в timezone организации!), выручка за месяц, новые клиенты (через `organization_customers` из 1.4).
3. `get_revenue(month)` — `GROUP BY service_id`, `GROUP BY date` по `bookings WHERE status='completed'` (`price_amount` — снимок цены). Платформенная комиссия — отдельной строкой после 5.4.
4. `get_bookings_stats(from, to)` — `COUNT ... FILTER (WHERE status = ...)` для всех статусов, включая `no_show` и `expired`.
5. Только `admin`.

**Готово, когда:**

- [x] Тесты с детерминированным seed: значения совпадают с ожидаемыми.



## Шаг 4.6 — Отзывы о мастерах

**Зависит от:** 1.3 (связь user ↔ customer), 2.7.

**Действия:**

1. Миграция `reviews`: `id`, `organization_id`, `booking_id` (`UNIQUE` — один отзыв на визит), `customer_id`, `personnel_id`, `rating` (CHECK 1–5), `comment`, `status` (`published`/`hidden`), `created_at`, `updated_at`.
2. `ReviewService.create`: бронь в статусе `completed`, принадлежит текущему клиенту, не старше N дней (❓A.9).
3. `POST /bookings/{id}/review` (привязка к визиту естественнее, чем к мастеру), `GET /personnel/{id}/reviews` (публично), `POST /reviews/{id}/hide` (admin — модерация).
4. Рейтинг мастера: денормализованные `personnel.rating_avg`, `rating_count`, пересчитываемые в той же транзакции, что и отзыв.

**Готово, когда:**

- [x] Тесты: отзыв на чужую бронь → 404; повторный отзыв → 409; отзыв на `confirmed` → 422.



### Что реализовано и чем отличается от плана

- **Удаление организации (4.1/4.3, A.7):** выбран вариант «soft-delete + анонимизация», физического `DELETE` нет, FK не менялись. Одной транзакцией: живые брони отменяются (`cancelled_by='business'`, причина `organization_deleted`, клиенты получают письма через обычный outbox), услуги и мастера получают `deleted_at`, все аккаунты бизнеса отключаются (токены отозваны, e-mail освобождён), данные клиентов, которые больше ничьи, стираются; `payment_transactions` и брони остаются архивом. Пишется событие `organization.deleted` (пока на него подписан только аудит; Stripe/Google/S3 подпишутся в фазе 5). **Срок хранения 3 года не принудительный** — автоматической очистки нет, есть только `organizations.deleted_at` как точка отсчёта.
- **Soft-delete (4.3):** `deleted_at` у `organizations`, `services`, `personnel`, `customer_profiles`. Уникальность телефона — частичный индекс `WHERE deleted_at IS NULL` (имя `uq_customer_profiles_phone_active`). `get()` сервисов скрывает удалённое (404); внутренние запросы для писем берут `include_deleted=True`, поэтому письма по старым броням по-прежнему содержат название услуги/имя мастера.
- `DELETE /customers/{id}`**:** профиль клиента глобальный (A.2), поэтому админ **убирает клиента из базы своего бизнеса**; сам профиль стирается (анонимизация, телефон освобождается), только если у него нет аккаунта и других бизнесов. `409`, пока у клиента есть активные брони.
- `DELETE /personnel/{id}` — `409` со списком броней (A.3: запрещать); аккаунт мастера отключается, неиспользованные приглашения удаляются. `DELETE /auth/me`**:** customer — отмена живых броней + анонимизация; staff — отключение аккаунта; последний admin — `409`.
- **PATCH (4.2):** тело разбирает `PatchModel` (`exclude_unset`; `null` допустим только у `customer.email`; пустое тело и неизвестные поля — 422). `PATCH /organizations/me` добавлен, старый `/{id}/settings` оставлен. **A.8:** новая длительность услуги сдвигает `ends_at` будущих живых броней (цена-снимок не меняется); при пересечении со следующей бронёй мастера — `409` и ничего не меняется; выход за рабочие часы не проверяется. `PATCH /customers/{id}` отказывает (`409`), если профиль принадлежит клиентскому аккаунту или ещё одному бизнесу. `PATCH /auth/me`: пароль — со старым паролем и отзывом всех сессий; e-mail применяется после перехода по ссылке из письма на новый адрес (`POST /auth/me/email/confirm`, таблица `email_change_tokens`, TTL 24 ч). Оптимистичная блокировка (`If-Match`) не делалась — в плане помечена как опциональная.
- **Поиск (4.4):** `GET /bookings` теперь сортируется по `starts_at`, курсор — `(starts_at, id)` (для клиента и мастера тоже); фильтры `status` (мульти), `personnel_id`, `customer_id`, `from` (включительно) / `to` (не включая). `GET /customers`: `phone` (после нормализации) и `q` (каждое слово — по имени, фамилии или e-mail). `GET /services`: `active`, `q`. `pg_trgm` + GIN по `services.name` и `customer_profiles.{first_name,last_name,email}`. `EXPLAIN` на 100k броней: `ix_bookings_org_start`, `ix_bookings_personnel_start`, `ix_bookings_customer_start` и `uq_customer_profiles_phone_active` используются; `q` по клиентам идёт через `BitmapOr` по трём GIN-индексам (на искусственных данных с общей подстрокой во всех строках планировщик выбирает seq scan — для реальных имён индекс используется).
- **Аналитика (4.5):** `services/analytics/` + `SqlAnalyticsRepository`; «сегодня» и «месяц» — в часовом поясе организации. `occupancy_rate` = занятые минуты / рабочие минуты мастеров за сегодня (с учётом исключений расписания). Отчёты одно-валютные (доминирующая валюта). Платформенная комиссия появится после 5.4. В отчёт по броням добавлены `held/confirmed/expired`.
- **Отзывы (4.6, A.9):** таблица `reviews`, `personnel.rating_avg/rating_count` пересчитываются в той же транзакции (с блокировкой строки мастера). Окно — 2 дня после окончания визита, редактирования нет, `POST /reviews/{id}/hide` пересчитывает рейтинг. Публичный список показывает только имя автора.

---



# Фаза 5 — Бизнес-фичи

> Перед стартом фазы закрыть вопросы ❓A.4, ❓A.5, ❓A.10, ❓A.11, ❓A.12.



## Шаг 5.1 — Stripe: базовая интеграция и вебхуки

**Зависит от:** 3.1, 3.2.
Без вебхуков статусы подписок и платежей не будут синхронизированы — это фундамент для 5.2–5.4.

**Действия:**

1. `services/payments/stripe_client.py` — тонкий адаптер над `stripe` SDK; ключи в `Settings`.
2. `POST /webhooks/stripe`: проверка подписи (`stripe.Webhook.construct_event` с `STRIPE_WEBHOOK_SECRET`), сохранение события в таблицу `stripe_events` (`id` = Stripe event id, `UNIQUE` → идемпотентность), обработка в воркере.
3. Все исходящие вызовы Stripe — с `idempotency_key`.
4. Расширить `payment_transactions`: статусы `pending`, `requires_action`, `succeeded`, `failed`, `refunded`, `partially_refunded`; поля `kind` (`full_payment`/`platform_fee`/`refund`), `stripe_payment_intent_id`, `platform_fee_amount`.
5. `PaymentService` + `SqlPaymentRepository` (сейчас у таблицы нет ни сервиса, ни репозитория).

**Готово, когда:**

- [x] Тест: событие с неверной подписью → 400; повторное событие обрабатывается один раз.
- [x] Локальная проверка через `stripe listen --forward-to`.



## Шаг 5.2 — Stripe Connect: онбординг бизнеса

**Проблема:** «остальное направляется Бизнесу» невозможно без connected account у бизнеса.

**Действия:**

1. `organizations.stripe_account_id`, `stripe_charges_enabled`, `stripe_payouts_enabled`.
2. `POST /billing/connect/onboarding-link` (admin) → Stripe Account Link; статусы — через вебхук `account.updated`.
3. Онлайн-оплата клиентами доступна только при `charges_enabled = true`.



## Шаг 5.3 — Подписка бизнеса и просрочки

**Зависит от:** 5.1, 4.1, ❓A.10.

**Действия:**

1. Миграции: `subscriptions` (`organization_id`, `stripe_customer_id`, `stripe_subscription_id`, `status`, `tier`, `current_period_end`, `included_personnel`), `invoices` (зеркало Stripe invoices + `penalty_percentage`, `penalty_amount`).
2. При регистрации бизнеса (1.5) — создать Stripe Customer и подписку (с trial — ❓A.10).
3. **Лимит мастеров:** в `PersonnelService.create()` — `COUNT(*) WHERE deleted_at IS NULL` с блокировкой строки подписки (`SELECT ... FOR UPDATE`), иначе две параллельные вставки обойдут лимит. Сверх лимита — 402 с предложением апгрейда или автоматическое увеличение `quantity` per-seat цены в Stripe (❓A.10).
4. Статус подписки — **из вебхуков** (`invoice.paid`, `invoice.payment_failed`, `customer.subscription.updated`), а не вычисляется в cron.
5. Задача `process_overdue` (3.2, раз в сутки):
  - штраф по шкале из ❓A.10 — как invoice item в Stripe (не локальная арифметика);
    - уведомления админу на каждом пороге и за 7/3/1 день до удаления;
    - удаление/анонимизация по политике 4.1 при достижении порога.
6. Ограничение функций при просрочке (например, запрет новых броней) — ❓A.10.
7. Реализовать `GET /billing/subscription`, `GET /billing/invoices`, `POST /billing/invoices/{id}/pay`, `POST /billing/payment-method` (через Stripe Checkout/SetupIntent — сырые токены карт на бэкенд не передаются). Удалить `POST /billing/system/process-overdue` из API.

**Готово, когда:**

- [x] Тест на каждую границу шкалы штрафов (включая промежуток 21–28 дней).
- [x] Тест: 2 параллельных `POST /personnel` при остатке лимита 1 → одна 201, одна 402.



## Шаг 5.4 — Оплата клиента и комиссия платформы 2.5%

**Зависит от:** 5.1, 5.2, 2.6, 2.8, ❓A.4, ❓A.5, ❓A.11.

**Действия:**

1. Миграция `bookings`: `payment_type` (`pay_now`/`pay_later`/`cash` — ❓A.11), `service_amount` (= текущий `price_amount`), `platform_fee_amount`, `total_amount`, `payment_status`.
2. Расчёт денег — **только** `Decimal`, округление `ROUND_HALF_UP` до 2 знаков; `platform_fee = service_amount * Decimal("0.025")` — фиксируется в брони при создании (снимок, как цена).
3. **Оплата сразу:** PaymentIntent на `total_amount` с `application_fee_amount = platform_fee` и `transfer_data.destination = stripe_account_id`. Бронь `held` → `confirmed` по вебхуку `payment_intent.succeeded`.
4. **Оплата потом:** SetupIntent (сохранение карты, `usage=off_session`) → бронь `confirmed` по вебхуку `setup_intent.succeeded`.
5. **Правило «5 часов»:** задача в воркере раз в минуту выбирает `pay_later` брони с `starts_at - now() <= 5h` и `platform_fee` не списан; списание off-session с `idempotency_key = f"fee:{booking_id}"`; статус — по вебхуку.
6. **Неуспешное списание** (SCA/`requires_action`, недостаточно средств): уведомить клиента со ссылкой на подтверждение; если не оплачено к T-N часов — политика ❓A.5 (отмена брони / оставить бизнесу на усмотрение).
7. **Отмена и возвраты:** правила по времени до визита (❓A.5) — что возвращается и возвращается ли комиссия. Refund через Stripe с `refund_application_fee` по политике.
8. Уведомление о списании — через outbox (email сейчас, Viber после 5.6).

**Готово, когда:**

- [x] Тест: двойной запуск задачи «5 часов» → одно списание.
- [x] Тест-кейсы на каждую строку политики отмены.
- [x] Ручной прогон в Stripe test mode: pay_now, pay_later, отказ карты, 3DS-карта.



## Шаг 5.5 — Google Calendar

**Зависит от:** 3.1, ❓A.12.

**Действия:**

1. OAuth2: `GET /integrations/google/connect` (admin/staff) → `GET /integrations/google/callback`; параметр `state` (CSRF) привязан к пользователю; scope минимальный (`calendar.events`).
2. Миграция `google_oauth_tokens`: `user_id` или `personnel_id` (чей календарь — ❓A.12), `access_token_encrypted`, `refresh_token_encrypted`, `expires_at`, `scopes`, `revoked_at`. Шифрование — Fernet / AES-GCM, ключ `TOKEN_ENCRYPTION_KEY` в `Settings` (отдельно от `SECRET_KEY`, с возможностью ротации).
3. `IntegrationService.handle` (через outbox relay): `confirmed` → insert event (сохранить `calendar_syncs.provider_event_id`); `rescheduled` → patch event; `cancelled`/`expired`/удаление мастера → delete event.
4. Обновление access-токена по refresh; при `invalid_grant` — пометить интеграцию отключённой и уведомить пользователя.
5. Синхронный `google-api-python-client` вызывать только из воркера, не из API-запроса.

**Готово, когда:**

- [x] Тесты с замоканным Google API на insert/patch/delete и истёкший токен.



## Шаг 5.6 — Viber (уведомления)

**Важно:** Viber Bot API **не умеет писать по номеру телефона** — только пользователям, которые сами подписались на бота (нужно хранить их `viber_user_id`). Рассылка по номеру — это платный Viber Business Messages через провайдера (Infobip, Vonage и т.п.). Выбор — ❓A.13.

**Действия (вариант «бот»):**

1. `POST /webhooks/viber` с проверкой подписи `X-Viber-Content-Signature`; обработка `subscribed`/`conversation_started` → привязка `viber_user_id` к клиенту (по deep-link с одноразовым токеном).
2. `customer_profiles.viber_user_id`, `notification_preferences` (каналы, согласие на рассылку).
3. Канал `viber` в `NotificationService` (через воркер, `httpx`), fallback на email.



## Шаг 5.7 — Telegram (техподдержка)

1. `aiogram` — асинхронный; в синхронном FastAPI-приложении проще вызывать Bot API через `httpx` напрямую или вынести бота отдельным процессом.
2. `POST /webhooks/telegram` с проверкой заголовка `X-Telegram-Bot-Api-Secret-Token`.
3. Пересылка в админский чат; ответы из админского чата — обратно пользователю (маппинг message_id ↔ chat_id в БД).



## Шаг 5.8 — Импорт данных из Zen24

**Зависит от:** 1.4, ❓A.14 (формат экспорта Zen24 — нужен реальный файл-пример).

**Проблема в старой версии плана:** «обернуть в единую транзакцию `_transaction()`» на текущей архитектуре невозможно — каждый метод репозитория открывает **свою** сессию и коммитит сам.

**Действия:**

1. Таблица `import_jobs` (`status`, `total`, `succeeded`, `failed`, `errors JSONB`).
2. `POST /integrations/import/zen24` (admin, `UploadFile`, лимит размера) → создаёт job, обработка в воркере; `GET /integrations/import/{job_id}` — прогресс и ошибки по строкам.
3. Отдельные bulk-методы репозиториев, работающие в **одной сессии** (Unit of Work), либо режим «dry-run → подтверждение → импорт».
4. Маппинг полей Zen24 → OnTime, нормализация телефонов (E.164), дедупликация клиентов (по телефону — upsert в `organization_customers`), идемпотентность повторного импорта того же файла.

**Готово, когда:**

- [ ] Тест на реальном файле-примере; повторный импорт не создаёт дубликатов; битая строка не ломает остальные (или откатывает весь импорт — по выбранному режиму).



## Шаг 5.9 — Файловое хранилище и портфолио мастеров

**Действия:**

1. `StorageService` (протокол + реализация на S3-совместимом хранилище через `boto3`; локально — MinIO в `docker-compose`).
2. Загрузка через **presigned URL** (клиент грузит напрямую в S3) — не через воркер API. Валидация MIME по содержимому (не по расширению), лимит размера, удаление EXIF.
3. Миграция `portfolio_items`: колонка сейчас называется `url` (не `image_url`) — переименовать в `storage_key` (хранить ключ, URL генерировать), добавить `description`. Уникальность `(personnel_id, position)` сделать `DEFERRABLE INITIALLY DEFERRED`, иначе переупорядочивание падает.
4. `POST /personnel/{id}/portfolio/upload-url`, `POST /personnel/{id}/portfolio` (подтверждение), `GET` (публично, по `position`), `PATCH` (порядок, описание), `DELETE` (+ удаление объекта в S3 через outbox).



## Шаг 5.10 — AI Result (визуализация результата)

**Зависит от:** 5.9, 1.3, ❓A.15.

**Действия:**

1. Подписка клиента: отдельный Stripe Product; таблица `customer_subscriptions` (статус — из вебхуков 5.1).
2. Таблица `ai_generations`: `customer_id`, `service_id`, `prompt`, `status` (`queued`/`running`/`succeeded`/`failed`), `storage_key`, `cost`, `created_at`.
3. `POST /ai/generations` → 202 + job id; генерация в воркере (10–30 с — нельзя держать поток API); `GET /ai/generations/{id}` — polling.
4. Квоты на клиента (в день/месяц), модерация промптов, учёт стоимости.
5. Модель выбрать на момент реализации (актуальная image-модель OpenAI или Stable Diffusion). Если используется фото клиента — это биометрические данные: явное согласие и срок хранения.

---



# Приложение A — Открытые бизнес-вопросы

Каждый вопрос блокирует отмеченные шаги. Ответы зафиксировать здесь.


| #    | Вопрос                                                                                                                                                                                                                                                                                                 | Блокирует     |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------- |
| A.1  | Каждый `staff` — это мастер (`personnel`)? Ответ: Да. Нужна ли роль «администратор салона без мастера»? Ответ: Да                                                                                                                                                                                      | 1.3, 1.6      |
| A.2  | Клиент — общий для платформы (один аккаунт во всех салонах) или у каждого бизнеса своя база? (рекомендация: оба уровня, см. 1.4) Ответ: общий.                                                                                                                                                         | 1.4, 5.8      |
| A.3  | Что делать с будущими бронями при отпуске/удалении мастера: запрещать или отменять с уведомлением? Ответ: запрещать.                                                                                                                                                                                   | 2.5, 4.3      |
| A.4  | Кто переводит бронь `held → confirmed`: оплата, админ, автоматически? Ответ: оплата. Нужно ли письмо на этапе `held`? Ответ: да. TTL удержания (15 мин?) Ответ: да.                                                                                                                                    | 2.6, 2.9, 5.4 |
| A.5  | Политика отмены: до какого момента бесплатно, возвращается ли комиссия 2.5%, что если списание за 5 часов не прошло? Ответ: отмена всегда бесплатна, если оплата не прошла, то система должна считать как отмена брони.                                                                                | 2.8, 5.4      |
| A.6  | Когда слать напоминания (24 ч, 2 ч)? Ответ: 24ч.                                                                                                                                                                                                                                                       | 3.4           |
| A.7  | Хранение финансовых данных при удалении организации: удалять, архивировать, анонимизировать? Ответ: архивировать. Срок хранения? Ответ: 3 года.                                                                                                                                                        | 4.1, 5.3      |
| A.8  | Меняется ли длительность уже созданных будущих броней при изменении услуги? Ответ: да.                                                                                                                                                                                                                 | 4.2           |
| A.9  | Сколько дней после визита можно оставить отзыв? Ответ: 2 дня. Можно ли редактировать? Ответ: нет.                                                                                                                                                                                                      | 4.6           |
| A.10 | Шкала штрафов: в коде описано `<7 дн +20%`, `<14 +40%`, `<21 +60%`, `≥28 удаление` — что происходит с 21-го по 27-й день? Ответ: +60%. Есть ли grace period и trial? Ответ: да, 14 дней. Блокируются ли функции при просрочке? Ответ: да. Мастер сверх лимита — запрет или автодоплата? Ответ: запрет. | 5.3           |
| A.11 | Как берётся 2.5% при оплате наличными? Нужна ли привязка карты в этом случае? Ответ: привязка карты обязательна (должна быть возможность выбрать "запомнить" либо "только эту слугу").                                                                                                                 | 5.4           |
| A.12 | Чей Google Calendar синхронизируется: каждого мастера, общий календарь бизнеса или оба? Ответ: оба -> админ видеть занятость каждого мастера, а мастер видит только своё.                                                                                                                              | 5.5           |
| A.13 | Viber: бот (бесплатно, нужна подписка клиента) или Business Messages по номеру (платно, через провайдера)? Ответ: бесплатно, без подписки.                                                                                                                                                             | 5.6           |
| A.14 | Формат экспорта Zen24 (нужен реальный файл-пример) Ответ: пока нету.                                                                                                                                                                                                                                   | 5.8           |
| A.15 | AI: генерация по тексту или по фото клиента? Ответ: оба варианта. Лимиты подписки? Ответ: до 70 запросов в месяц.                                                                                                                                                                                      | 5.10          |


---



# Приложение B — Граф зависимостей (кратко)

```
0.1 → 0.2 → 0.3 → 0.4 → 0.5
                 ↓
1.1 → 1.2      1.3 → 1.4 → 1.5 → 1.6 ;  1.7, 1.8 — независимо
                                   ↓
2.1 … 2.9  (2.6 требует ❓A.4)
                                   ↓
3.1 → 3.2 → 3.3, 3.4 ;  3.5, 3.6 — независимо
                                   ↓
4.1 → 4.3 ;  4.2, 4.4 → 4.5 ;  4.6
                                   ↓
5.1 → 5.2 → 5.3, 5.4 ;  5.5, 5.6, 5.7 (после 3.1) ;  5.8 ;  5.9 → 5.10
```



# Приложение C — Что изменилось относительно предыдущей версии

- **Удалено как выполненное:** Dockerfile и `.dockerignore`.
- **Исправлены неточности:** DELETE-заглушек 10, а не 16; каскадное удаление организаций **не** настроено; колонка портфолио — `url`, не `image_url`; SQLite для тестов невозможен; `EXCLUDE` нельзя сделать зависимым от `now()`; `no_show` не требует изменения `EXCLUDE`; проверка health через `services[...] is not None` ничего не проверяет; `mypy strict` в CI сразу упадёт; единая транзакция для импорта невозможна без Unit of Work.
- **Добавлены P0:** privilege escalation в регистрации (1.5), refresh-токен как access-токен (1.1), модель пользователей без связи с клиентами/мастерами (1.3), глобальный список клиентов (1.4), CORS `*` с credentials (0.2), 500 на длинных паролях из-за bcrypt 5 (1.7).
- **Добавлена архитектура надёжности:** outbox relay (3.1), отдельный процесс воркера с advisory locks (3.2), асинхронная отправка email (3.3), вебхуки и идемпотентность Stripe (5.1), Stripe Connect (5.2).
- **Добавлены баги бронирования:** перенос без проверки рабочих часов, бронь в прошлом, неактивные услуги, необработанный `ExclusionViolation` при переносе (2.1, 2.2), HTML-инъекция в письмах (2.9).
- **Критерии приёмки** — у каждого шага (вместо отдельного пункта «добавить DoD»).

