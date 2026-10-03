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
| Worker | `python -m workers` | Outbox relay, e-mail queue, scheduled jobs. Handlers for booking, billing, calendar, and payment events run here. |

A request that changes a booking commits the row and a `domain_outbox` event together. The worker's relay claims unpublished rows (`SKIP LOCKED`), publishes them on the in-process `EventBus`, and marks them delivered. Scheduled jobs take a PostgreSQL advisory lock, so more than one worker is safe.

```mermaid
flowchart LR
    Client --> API
    API --> DB[(PostgreSQL)]
    Worker --> DB
    Worker --> SMTP
    Worker --> Stripe
    Worker --> Google
    Worker --> S3["S3-compatible storage"]
    API --> Stripe
    API --> S3
```

Each worker cycle, in order: relay a batch of outbox events, deliver queued e-mail, then run any scheduled job that is due.

| Job | Cadence | What it does |
| --- | --- | --- |
| `expire_held_bookings` | 1 min | `held` bookings past `held_until` become `expired` |
| `send_reminders` | 5 min | Queue reminder e-mails |
| `cleanup_expired_tokens` | 1 day | Drop expired auth tokens |
| `purge_outbox` | 1 day | Delete delivered outbox rows past retention |
| `charge_platform_fees` | 1 min | Charge the user fee for `pay_later` / `cash` bookings that were not prepaid and are inside the five-hour window |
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
        Extra["AI, Portfolio, Google Calendar, Viber, Telegram"]
        Bus["EventBus"]
        Relay["OutboxRelay"]
    end

    subgraph Ports["Protocols"]
        Stores["*Store protocols"]
        Edges["EmailSender, PaymentGateway, StorageService, ImageProvider"]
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

### 2.1 Dependency inversion

Domain services (`services/<domain>/service.py`) do not import SQLAlchemy models, the engine, or FastAPI. Each domain that persists state declares a `Protocol` in `protocols.py`. `container.build_services` constructs the `Sql*` repositories and third-party adapters and passes them in.

`main.py` calls `build_services(SmtpEmailSender(), default_adapters())` and stores the result on `app.state.services`. Route handlers receive services through `Depends` providers in `api/dependencies.py`. Tests pass fake adapters via `Adapters`.

### 2.2 What runs in the request vs the worker

Inside a request: validation, the booking state machine, the transactional outbox insert, Stripe intent creation, and presigned upload URLs.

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
- **Outbox and e-mail**: both queues use `SKIP LOCKED`.
- **Jobs**: one advisory lock per job name.

### 2.5 Pagination and logging

List endpoints return `Page[T]` (`items`, `next_cursor`, `limit`). The cursor is a base64 keyset token. Booking lists are ordered by start time; most other collections are ordered by `created_at, id`.

`structlog` is configured in `services/logging.py`. HTTP middleware binds `X-Request-ID` (generated when the client omits it) for the life of the request.

### 2.6 Outside edges

| Adapter | Used for |
| --- | --- |
| `SmtpEmailSender` | Transactional mail. Local Compose uses Mailpit. |
| Stripe (`PaymentGateway`) | Booking payments, Connect, subscriptions, AI checkout. Empty keys disable the integration; billing stays in local trial mode. |
| `boto3` S3 client | Portfolio and AI images. Compose runs RustFS on port 9000. Missing keys yield `UnconfiguredStorage`. |
| Google Calendar | OAuth tokens encrypted with `TOKEN_ENCRYPTION_KEY`. |
| Viber / Telegram | Optional; constructed only when tokens are set. |
| OpenAI image provider | `httpx` client behind `ImageProvider`. The worker runs generations, not the API process. |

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
│   ├── repositories/          # Sql* implementations of the protocols
│   └── engine.py              # Engine and SessionFactory
├── services/<domain>/         # models.py, protocols.py, service.py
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

1. Add `services/<domain>/` with models, a storage `Protocol`, and the service. Export the public types from `__init__.py`.
2. Add `database/models/<domain>.py` and an Alembic revision. Implement `database/repositories/<domain>.py` against the protocol.
3. Construct both in `container.build_services`. If the service reacts to domain events, `events.subscribe(...)` there. Handlers run in the worker.
4. Add `get_<domain>_service()` in `api/dependencies.py`, an `APIRouter` in `api/v1/<domain>.py`, and `include_router` in `api/router.py`.
5. Authorize with `require_role` from `api/guards.py`. Take the organization from `tenant_id(user)`, not from the body.
