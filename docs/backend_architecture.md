# Backend Architecture & Engineering Guide

> **Audience**: Software Engineers
> **System**: Market View Scheduling Backend  
> **Tech Stack**: Python 3.13+, FastAPI, SQLAlchemy 2.0 (Core & ORM), Pydantic v2, Structlog

---

## 1. Minimal Schema of Module Dependencies

The backend is structured around a modular monolith pattern with clean hexagonal boundaries. High-level services depend exclusively on abstract Protocols (DIP), with concrete database repositories injected at the composition root (`main.py`).

```mermaid
flowchart TD
    subgraph Presentation["1. Presentation Layer (FastAPI Routers)"]
        Router["API Routers (/api/v1/*)"]
    end

    subgraph Domain["2. Domain & Application Services"]
        OrgSvc["OrganizationService"]
        CatSvc["CatalogService"]
        CustSvc["CustomerService"]
        PersSvc["PersonnelService"]
        AvailSvc["AvailabilityService"]
        BookSvc["BookingService"]
        
        EventBus["EventBus (In-Memory Pub/Sub)"]
        
        NotifSvc["NotificationService"]
        IntegSvc["IntegrationService"]
        AuditSvc["AuditService"]
        AuthSvc["AuthService"]
        EmailSvc["EmailService"]
    end

    subgraph Abstraction["3. Storage & Integration Protocols (ISP / DIP)"]
        OrgStore["OrganizationStore"]
        CatStore["ServiceStore"]
        CustStore["CustomerStore"]
        PersStore["PersonnelStore"]
        BookStore["BookingStore"]
        NotifStore["NotificationStore"]
        IntegStore["CalendarSyncStore"]
        AuditStore["AuditStore"]
        UserStore["UserStore"]
        EmailSender["EmailSender"]
    end

    subgraph Persistence["4. Persistence Layer (database/repositories)"]
        SQLRepos["Sql*Repository Implementations"]
        DBEngine["PostgreSQL Engine & SessionFactory"]
        SMTPAdapter["SmtpEmailSender Adapter"]
    end

    Router --> Domain
    
    BookSvc --> CatSvc
    BookSvc --> CustSvc
    BookSvc --> PersSvc
    BookSvc --> AvailSvc
    BookSvc --> EventBus

    AvailSvc --> CatSvc
    AvailSvc --> PersSvc
    AvailSvc -.->|"occupied query"| BookStore

    EventBus -.->|"booking.* events"| NotifSvc
    EventBus -.->|"booking.* events"| IntegSvc
    EventBus -.->|"booking.* events"| AuditSvc

    NotifSvc --> EmailSvc
    AuthSvc --> EmailSvc

    OrgSvc --> OrgStore
    CatSvc --> CatStore
    CustSvc --> CustStore
    PersSvc --> PersStore
    BookSvc --> BookStore
    NotifSvc --> NotifStore
    IntegSvc --> IntegStore
    AuditSvc --> AuditStore
    AuthSvc --> UserStore
    EmailSvc --> EmailSender

    SQLRepos -.->|implements| Abstraction
    SQLRepos --> DBEngine
    SMTPAdapter -.->|implements| EmailSender
```

---

## 2. Core Architectural Principles & Design Decisions

### 2.1 Dependency Inversion (DIP) & Composition Root
- **Rule**: Domain services (`services/*/service.py`) **never** import concrete SQL repositories, SQLAlchemy models, or database engines.
- **Contract**: Each domain module defines a storage `Protocol` in `services/*/protocols.py` (e.g. `BookingStore`, `PersonnelStore`) detailing only the data access signatures it requires (Interface Segregation Principle).
- **Composition Root (`main.py`)**: All concrete dependencies (`SessionFactory`, `Sql*Repository`) are instantiated once and injected into services via constructors:
  ```python
  # main.py
  booking_repo = SqlBookingRepository(SessionFactory)
  bookings = BookingService(
      catalog=catalog,
      customers=customers,
      personnel=personnel,
      events=events,
      validate_slot=validate_slot,
      store=booking_repo,
  )
  ```

### 2.2 Event-Driven Decoupling (`EventBus`)
- The booking lifecycle emits domain events (`booking.held`, `booking.confirmed`, `booking.rescheduled`, `booking.cancelled`, `booking.completed`).
- Secondary concerns (**notifications**, **calendar sync**, and **audit trails**) are registered as subscribers on the `EventBus`.
- When appointment events fire, `NotificationService` records the notification in the database and dispatches customer emails via `EmailService` using responsive HTML templates.
- Events are published **after** the primary database transaction has safely committed, preventing nested transaction deadlocks.

### 2.3 Domain Exception Hierarchy & Centralized Translation
- Data and service layers do not depend on presentation frameworks (no `from fastapi import HTTPException` in repositories).
- All infrastructure-agnostic errors inherit from `DomainError` in `services/exceptions.py`:
  - `NotFoundError` (Resource does not exist) $\rightarrow$ HTTP 404
  - `SlotConflictError` (Time slot overlaps active booking) $\rightarrow$ HTTP 409
  - `StateTransitionError` (Invalid state machine transition) $\rightarrow$ HTTP 409
  - `ConflictError` (Unique violation, e.g. duplicate phone) $\rightarrow$ HTTP 409
  - `ValidationError` (Business validation rule violated) $\rightarrow$ HTTP 422
- Global exception handlers in `main.py` intercept domain exceptions and format standardized JSON responses.

### 2.4 ACID Guarantees & Concurrency Control
- **Atomic Booking + Outbox**: `SqlBookingRepository.add()` commits both the `BookingRow` and `DomainOutboxRow` in an atomic SQL transaction block.
- **Pessimistic Locking**: `set_status()` and `reschedule()` execute `SELECT ... FOR UPDATE` on `BookingRow`. This eliminates split-brain state machine transitions under high concurrency.
- **Overlap Prevention**: Double-bookings are blocked directly by the PostgreSQL `EXCLUDE USING gist` storage constraint.

### 2.5 N+1 Query Elimination & Keyset Pagination
- **No Per-Row DB Loops**: Repositories batch-load secondary associations (e.g., personnel working hours and service IDs) via SQL `WHERE id IN (...)` and map them in memory ($O(1)$ query overhead).
- **Keyset Pagination**: All list operations accept `cursor` (base64 of `created_at|id`) and `limit`, executing $O(\log n)$ indexed range comparisons:
  ```python
  WHERE (created_at > cursor_ts) OR (created_at == cursor_ts AND id > cursor_id)
  ORDER BY created_at ASC, id ASC
  LIMIT limit + 1
  ```
- Standardized `Page[T]` envelope (`items`, `next_cursor`, `limit`) returned to callers.

### 2.6 Structured Logging & Request Tracing
- Structured logging via `structlog` (`services/logging.py`).
- HTTP middleware binds `X-Request-ID` to the logging context variables for each request, propagating correlation IDs throughout all service logs.

---

## 3. Directory Layout & Module Structure
 
```text
market-view-backend/
├── api/                       # API Presentation Layer
│   ├── router.py              # Aggregator router mounting all domain endpoints
│   ├── dependencies.py        # FastAPI Depends() dependency providers
│   ├── v1/                    # Unified API v1 Endpoints
│   │   └── <domain>.py        # Domain-specific APIRouters (HTTP handling only)
│   └── __init__.py
├── database/                  # Concrete Persistence Layer
│   ├── models/                # SQLAlchemy 2.0 ORM Declarative Models
│   ├── repositories/          # Concrete Sql*Repository implementations
│   ├── engine.py              # Engine setup & SessionFactory connection pool
│   └── verify.py              # 9-point automated PostgreSQL verification suite
├── services/                  # Pure Domain & Application Services
│   ├── <domain>/              # Each domain service is decoupled into:
│   │   ├── models.py          # Pure Pydantic domain models & schemas
│   │   ├── protocols.py       # Decoupled storage Protocols (DIP / ISP)
│   │   ├── service.py         # Pure business logic Service class
│   │   └── __init__.py        # Public domain exports
│   ├── shared/                # EventBus & DomainEvent abstractions
│   ├── exceptions.py          # Pure domain exception hierarchy
│   ├── pagination.py          # Keyset pagination utilities (Page[T])
│   └── logging.py             # Structlog configuration & factory
├── alembic/                   # Database migration engine
│   └── versions/              # Version-controlled schema migrations
├── docs/                      # Technical documentation
│   ├── backend_architecture.md# This document (for backend developers)
│   ├── database_architecture.md# Schema & persistence guide (for data engineers)
│   └── api.md                 # Contract & endpoints guide (for frontend engineers)
├── main.py                    # Composition Root & FastAPI Application factory
└── pyproject.toml             # Pinned project dependencies & linting toolchains
```

---

## 4. How to Extend the Backend

1. **Adding a New Domain Service**:
   - Create `services/<domain>/models.py` for domain schemas and DTOs.
   - Create `services/<domain>/protocols.py` defining the `StorageProtocol(Protocol)` interface.
   - Create `services/<domain>/service.py` implementing `<Domain>Service`.
   - Export public models and services in `services/<domain>/__init__.py`.
   - Add a dependency provider `get_<domain>_service()` in `api/dependencies.py`.
   - Create `api/v1/<domain>.py` declaring the `APIRouter` and using `Depends(get_<domain>_service)`.
   - Mount router in `api/router.py`.
2. **Implementing Its Persistence**:
   - Create `database/models/<domain>.py` inheriting from `database.base.Base`.
   - Create `database/repositories/<domain>.py` inheriting from `BaseSqlRepository` implementing the service's `Protocol`.
3. **Registering in Composition Root (`main.py`)**:
   - Instantiate repository passing `SessionFactory`.
   - Instantiate service passing repository.
   - Subscribe service to domain events if needed (`events.subscribe(...)`).
   - Store service instance in `app.state.services`.
