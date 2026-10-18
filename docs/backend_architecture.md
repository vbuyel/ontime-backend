# Backend Architecture & Engineering Guide

> **Audience**: Software Engineers
> **System**: On Time Scheduling Backend
> **Tech Stack**: Python 3.13+, FastAPI, SQLAlchemy 2.0, Pydantic v2, PostgreSQL, Structlog

---

## 1. Process model

Two processes share one composition root (`container.py`):

| Process | Entry | Responsibility |
| --- | --- | --- |
| API | `uvicorn main:app` | HTTP only. Writes state and outbox rows in the request transaction. Does not run domain-event handlers. |
| Worker | `python -m workers` | Outbox relay, e-mail and Telegram queues, scheduled jobs. Handlers for booking, billing, calendar, payment and Telegram events run here. |

A request that changes a booking commits the row and a `domain_outbox` event together. The worker's relay claims unpublished rows (`SKIP LOCKED`), publishes them on the in-process `EventBus`, and marks them delivered. Scheduled jobs take a PostgreSQL advisory lock, so more than one worker is safe.

```mermaid
flowchart LR
    Client --> API
    API --> DB[(PostgreSQL)]
    Worker --> DB
    Worker --> SMTP
    Worker --> Telegram["Telegram Bot API"]
    Worker --> Stripe
    Worker --> Google
    Worker --> S3["S3-compatible storage"]
    API --> Stripe
    API --> S3
```

Each worker cycle, in order: relay a batch of outbox events, deliver queued e-mail and Telegram messages (two independent queues), then run any scheduled job that is due.

| Job | Cadence | What it does |
| --- | --- | --- |
| `expire_held_bookings` | 1 min | `held` bookings past `held_until` are cancelled (`confirmation_timeout`) |
| `send_reminders` | 5 min | Queue reminders at the times each client chose (default 24 h; e-mail and Telegram) |
| `check_slot_watches` | 5 min | Notify clients whose watched date and time became free (also runs right after `booking.cancelled` / `expired` / `rescheduled`) |
| `flag_unconfirmed_visits` | 15 min | Alert staff once per visit starting within 3 h whose client got a Telegram reminder but did not press «Приду» |
| `cleanup_expired_tokens` | 1 day | Drop expired auth tokens |
| `purge_outbox` | 1 day | Delete delivered outbox rows past retention |
| `purge_telegram` | 1 day | Drop support routing rows and seen update ids older than 30 days, and expired link tokens |
| `process_overdue` | 1 day | Subscription overdue penalties |
| `ai_generations` | 10 s | Drain the image-generation queue |

---

## 2. Layers

```mermaid
flowchart TD
    subgraph Presentation["Presentation"]
        Routers["api/v1 routers"]
        Guards["api/guards.py RBAC"]
    end

    subgraph Root["Composition root"]
        Container["container.build_services"]
    end

    subgraph Domain["Domain services"]
        Book["BookingService"]
        Avail["AvailabilityService"]
        Cat["Catalog / Personnel / Customer / Organization"]
        Auth["AuthService"]
        Side["Notifications, Audit, Integrations, Reviews, Analytics"]
        Money["Payments, Billing, Stripe webhooks"]
        Extra["AI, Portfolio, Google Calendar, Messaging, Telegram"]
        Bus["EventBus"]
        Relay["OutboxRelay"]
    end

    subgraph Ports["Abstract classes (ABC)"]
        Stores["Abstract*Repository (BaseRepository)"]
        Edges["EmailSender, PaymentGateway, ObjectStorage, ImageProvider, ..."]
    end

    subgraph Adapters["Adapters"]
        Repos["database/repositories Sql*"]
        SMTP["SmtpEmailSender"]
        StripeA["Stripe gateway"]
        Obj["boto3 S3 client"]
    end

    Routers --> Guards
    Routers --> Domain
    Container --> Domain
    Container --> Adapters
    Book --> Bus
    Relay --> Bus
    Domain --> Ports
    Repos -.-> Stores
    SMTP -.-> Edges
    StripeA -.-> Edges
    Obj -.-> Edges
    Repos --> DB[(PostgreSQL)]
```

### 2.1 Class hierarchy and dependency inversion

Every service, repository and adapter inherits an abstract base class (`abc.ABC`). Abstract classes live in their own modules, separate from the implementations:

| Module | Abstract class | Implemented by |
| --- | --- | --- |
| `services/shared/base_service.py` | `BaseService` (root of all services) | every `Abstract*Service` |
| `services/shared/base_event_handler.py` | `EventHandlingService(BaseService)`, abstract `handle(event)` | services subscribed to the `EventBus` |
| `services/<domain>/base.py` | `Abstract<Domain>Service` (the domain's public use cases) | `services/<domain>/service.py` |
| `services/shared/base_repository.py` | `BaseRepository` (root of all storage contracts) | every `Abstract*Repository` |
| `services/<domain>/repository.py` | `Abstract<Domain>Repository` | `database/repositories/<domain>.py` |
| `database/repositories/base.py` | `BaseSqlRepository` (sessions and transactions) | every `Sql*Repository` |
| `services/<domain>/ports.py` | third-party ports: `PaymentGateway`, `ObjectStorage`, `ImageProvider`, `PromptRewriter`, `RegionParser`, `TextModel`, `GoogleCalendarApi`, `TelegramApi`, `EmailSender` | Stripe, S3, AI providers, Google, Telegram and SMTP adapters, plus the test fakes |

```text
BaseService                          BaseRepository                 BaseSqlRepository
└── AbstractBookingService           └── AbstractBookingRepository  │
    └── BookingService                   └────── SqlBookingRepository ┘
```

Rules:

- Collaborators are typed with the **abstract** class, never the concrete one (`BookingService` receives `AbstractCatalogService` and `AbstractBookingRepository`). Only `container.py` names concrete classes.
- Domain services do not import SQLAlchemy models, the engine, FastAPI, or anything from `database/`.
- `container.build_services` returns a typed `services.registry.Services` dataclass whose fields are the abstract types. The API (`api/dependencies.py`) and the worker read it by attribute.
- Test doubles (`tests/fakes.py`) inherit the same ports, so a missing method fails at construction time instead of in the middle of a test.

`main.py` calls `build_services(SmtpEmailSender(), default_adapters())` and stores the result on `app.state.services`. Route handlers receive services through `Depends` providers in `api/dependencies.py`. Tests pass fake adapters via `Adapters`.

#### Single responsibility, typed values, constructor injection

- **One reason to change per class.** A domain that grew past one job is split into small collaborators behind the same public service. `notifications` has `BookingNotifier`, `AccountNotifier`, `NotificationDispatcher`, `reminders.py` and per-channel senders; `billing` has `plan.py`, `pricing.py`, `penalty.py`, `overdue.py`, `connect.py`, `provisioning.py` and the Stripe webhook consumers; `payments` has `cards.py`, `charges.py`, `refunds.py`, `webhooks.py` and `scenarios.py`. The public `*Service` only delegates.
- **Open for extension.** New behaviour is a new class that is registered, not an `if` in an existing one: a `NotificationChannel` for a new channel, a `StripeEventConsumer` (`payments/webhooks_base.py`) for a new Stripe event.
- **Repositories return typed values, not `dict`.** Each domain has `records.py` with frozen dataclasses that inherit `services/shared/base_record.py:BaseRecord` (`to_dict()` / `to_api_dict()` for the API edge). The domain reads attributes, so a typo is a type error, not a `KeyError`.
- **No setter injection.** Every collaborator is a required constructor argument, so an object is never half-built. Cycles are broken with a small abstract port, not with `service.attach(other)`.
- **Function size.** A function is at most 20 lines of code (blank lines, comments and docstrings excluded, nested functions count toward the parent) and a line is at most 100 characters. One statement per line. A function that needs more is split into named helpers.

### 2.2 What runs in the request vs the worker

Inside a request: validation, the booking state machine, the transactional outbox insert, the SetupIntent that saves a card, the single charge when an admin confirms, and presigned upload URLs.

Only in the worker: notification fan-out, audit rows, calendar sync, Google Calendar updates, payment side effects on cancel/expire, billing reactions to `organization.registered`, Stripe event processing (`stripe.event`), portfolio cleanup on `storage.object_deleted`, and the welcome e-mail on `user.registered`.

Subscribers must be idempotent. The relay redelivers until `published_at` is set, then dead-letters after `OUTBOX_MAX_ATTEMPTS`.

Booking events: `booking.held`, `booking.confirmed`, `booking.rescheduled`, `booking.cancelled`, `booking.completed`, `booking.no_show`, `booking.expired`.

### 2.3 Domain errors

Repositories and services raise `DomainError` subclasses from `services/exceptions.py`. Handlers in `main.py` map them to JSON `{"detail": "..."}`:

| Exception | HTTP |
| --- | --- |
| `AuthenticationError` | 401 (`WWW-Authenticate: Bearer`) |
| `PermissionDeniedError` | 403 |
| `NotFoundError` | 404 |
| `PaymentRequiredError` | 402 |
| `SlotConflictError`, `StateTransitionError`, `ConflictError` | 409 |
| `ValidationError` | 422 |
| `QuotaExceededError` | 429 |
| `ExternalServiceError` | 502 |
| other `DomainError` | 400 |

A resource that belongs to another organization is `NotFoundError`, not `PermissionDeniedError`.

### 2.4 Concurrency

- **Overlap**: `EXCLUDE USING gist` on `bookings` for `status IN ('held', 'confirmed')`. A second insert becomes `SlotConflictError`.
- **State changes**: `set_status` and `reschedule` lock the booking row with `SELECT … FOR UPDATE`.
- **Outbox, e-mail and Telegram**: all three queues use `SKIP LOCKED`.
- **Jobs**: one advisory lock per job name.

### 2.5 Pagination and logging

List endpoints return `Page[T]` (`items`, `next_cursor`, `limit`). The cursor is a base64 keyset token. Booking lists are ordered by start time; most other collections are ordered by `created_at, id`.

`structlog` is configured in `services/logging.py`. HTTP middleware binds `X-Request-ID` (generated when the client omits it) for the life of the request.

Credentials are kept out of logs and error columns: `core.privacy.scrub_secrets` removes the Telegram bot token and webhook secret from every stored or logged error (`truncate_error`) and from third-party log records, and the `httpx` logger is held at `WARNING` because it prints the request URL, which for the Bot API contains the token.

### 2.6 Outside edges

| Adapter | Used for |
| --- | --- |
| `SmtpEmailSender` | Transactional mail. Local Compose uses Mailpit. |
| Stripe (`PaymentGateway`) | Booking payments, Connect, subscriptions, AI checkout. Empty keys disable the integration; billing stays in local trial mode. |
| `S3Storage` (`ObjectStorage`) | Portfolio and AI images. Compose runs RustFS on port 9000. Missing keys yield `UnconfiguredStorage`. |
| Google Calendar | OAuth tokens encrypted with `TOKEN_ENCRYPTION_KEY`. |
| Telegram Bot API | Notifications, account linking and tech support. Constructed only when `TELEGRAM_BOT_TOKEN` is set. Called only by the worker. |
| Image providers | Cloudflare Workers AI and OpenAI, `httpx` clients behind `ImageProvider`; `AI_PROVIDER=auto` tries Cloudflare first. Hosted APIs only: there is no self-hosted model. The worker runs generations, not the API process. |
| Text models | Cloudflare / OpenAI chat behind `TextModel` (`complete_json`), built from the same keys (`services/ai/text.py`). Used by the Telegram assistant; provider trouble returns `None`, never an exception. |

---

## 3. Directory layout

```text
on-time-backend/
├── api/
│   ├── router.py              # Mounts every v1 router under /api/v1
│   ├── dependencies.py        # Depends() providers
│   ├── guards.py              # Role and tenant checks
│   └── v1/                    # One module per HTTP resource
├── container.py               # Composition root (API and worker)
├── core/                      # Settings, rate limit, token encryption
├── database/
│   ├── models/                # SQLAlchemy 2.0 models
│   ├── repositories/          # Sql*Repository(BaseSqlRepository, Abstract*Repository)
│   └── engine.py              # Engine and SessionFactory
├── services/<domain>/         # models.py, base.py (abstract service), repository.py (abstract
│                              # repository), ports.py (abstract adapters), service.py
├── services/shared/           # BaseService, EventHandlingService, BaseRepository, EventBus
├── services/registry.py       # Typed Services registry (abstract types)
├── workers/                   # Relay, e-mail drain, scheduler
├── alembic/versions/
├── main.py                    # FastAPI factory, middleware, exception map
└── docs/
    ├── backend_architecture.md
    ├── database_architecture.md
    └── api.md
```

Domain packages: `organizations`, `catalog`, `personnel`, `customers`, `availability`, `bookings`, `auth`, `notifications`, `email`, `integrations`, `audit`, `reviews`, `analytics`, `payments`, `billing`, `ai`, `portfolio`, `storage`, `outbox`, `messaging`.

---

## 4. How to extend the backend

1. Add `services/<domain>/` with `models.py`, `repository.py` (`Abstract<Domain>Repository(BaseRepository)`), `base.py` (`Abstract<Domain>Service(BaseService)`, or `EventHandlingService` if it reacts to events) and `service.py` (`<Domain>Service(Abstract<Domain>Service)`). Type every collaborator with its abstract class. Export the public types from `__init__.py`.
2. Add `database/models/<domain>.py` and an Alembic revision. Implement `class Sql<Domain>Repository(BaseSqlRepository, Abstract<Domain>Repository)` in `database/repositories/<domain>.py`.
3. Construct both in `container.build_services` and add a field (typed with the abstract class) to `services.registry.Services`. If the service reacts to domain events, `events.subscribe(...)` there. Handlers run in the worker.
4. Add `get_<domain>_service()` returning the abstract type in `api/dependencies.py`, an `APIRouter` in `api/v1/<domain>.py`, and `include_router` in `api/router.py`.
5. Authorize with `require_role` from `api/guards.py`. Take the organization from `tenant_id(user)`, not from the body.

---

## 5. Notification channels and Telegram

### 5.1 Fan-out

`NotificationService.handle` runs in the worker. For a booking event it resolves the recipients and enqueues one row per recipient and channel; it makes no network call.

| Recipient | Resolved from | E-mail | Telegram |
| --- | --- | --- | --- |
| Client | `customer_profiles.email`; the account behind the profile for consent and chat | yes | if the account linked a chat |
| Master | `users.personnel_id = booking.personnel_id` | yes | if linked |
| Admins | `users.role = 'admin'` in the booking's organization | yes | if linked |

Rules: a user is notified once even when they hold two roles; `email_enabled` and `telegram_enabled` are independent; a linked chat is the opt-in (no binding, no Telegram message, whatever the preference says); a client without an account (walk-in) gets e-mail only. Dedupe keys include the recipient (`<event id>:<channel>:<user id>`), so redelivery of an event never duplicates a message. Message bodies are in `services/notifications/text.py`.

A permanent Bot API failure (403: the user blocked the bot) fails the row at once and removes the binding; other failures retry with back-off and dead-letter like e-mail.

### 5.2 Linking

`POST /notifications/telegram/link` mints a 256-bit token, stores its SHA-256 hash and returns `https://t.me/<bot>?start=<token>`. Telegram delivers the click as `/start <token>`.

1. The webhook verifies the secret, classifies the update, replaces the token by its hash and writes `telegram_updates` plus a `telegram.update` outbox row in one transaction. It returns 200.
2. The worker consumes the token: delete first, then check expiry and that the user is active, then bind. A replay always fails.
3. A chat that already belongs to another user is refused, never rebound.

`/stop`, a `my_chat_member` update with status `kicked` or `left`, and `DELETE /notifications/telegram/link` unlink.

### 5.3 Support

A message from a private chat that is not a command is forwarded to the single `TELEGRAM_ADMIN_CHAT_ID`; the forwarded copy is recorded in `telegram_message_map`. Staff answer by replying to the copy in that chat. Commands (`/start`, `/stop`, `/help`) are never forwarded. Group chats other than the admin chat are ignored. Support is optional: without an admin chat id, notifications still work.

### 5.4 Inline buttons

`TelegramApi` sends inline keyboards (`Button` = callback data or url) and edits / answers pressed buttons. A pressed button arrives as a `callback_query` update; the webhook stores it as a `telegram.callback` outbox event (private chats only). In the worker `CallbackDispatcher` resolves the user from the chat binding and hands the payload to the `CallbackHandler` whose `prefix` matches the part of `callback_data` before the first `:`. New features register a handler in `container.py`; they never add an `if` to the dispatcher. Handlers must be idempotent and must check that the user owns what the button refers to. `callback_data` is at most 64 bytes, so longer references go through short tokens.

| Prefix | Handler | Buttons |
| --- | --- | --- |
| `rem` | `ReminderReplies` | «Приду» (`rem:ok:<booking>`), «Отменить» (`rem:no:` → «Да, отменить» `rem:cx:`) under a reminder |

A url button is added to a reminder only when `FRONTEND_URL` is https (Telegram rejects localhost).

### 5.5 Security rules

* The webhook secret is the only authentication of inbound updates; it must be at least 32 characters, and an empty value closes the endpoint.
* The bot token never reaches a log or database column (see 2.5). The adapter rebuilds errors without the URL.
* No `parse_mode` is ever sent: tenant-controlled names cannot become markup or links.
* Messages to staff never include a client's phone or e-mail.
* `deactivate_users` removes the binding, link tokens and preferences, because the user row survives erasure.
