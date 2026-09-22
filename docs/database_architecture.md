# Database Architecture & Persistence Layer

This document details the PostgreSQL persistence layer implemented for the scheduling backend, detailing its relational design, transactional ACID guarantees, and adherence to Object-Oriented Programming (OOP) and SOLID design principles.

```mermaid
flowchart TB
    subgraph ServiceLayer["Domain Services Layer (services/*/core.py)"]
        OrgService["OrganizationService"]
        CatService["CatalogService"]
        CustService["CustomerService"]
        PersService["PersonnelService"]
        BookService["BookingService"]
        NotifService["NotificationService"]
        IntegService["IntegrationService"]
        AuditService["AuditService"]
    end

    subgraph ProtocolLayer["Storage Protocols (DIP / ISP)"]
        OrgStore["OrganizationStore (Protocol)"]
        CatStore["ServiceStore (Protocol)"]
        CustStore["CustomerStore (Protocol)"]
        PersStore["PersonnelStore (Protocol)"]
        BookStore["BookingStore (Protocol)"]
        NotifStore["NotificationStore (Protocol)"]
        IntegStore["CalendarSyncStore (Protocol)"]
        AuditStore["AuditStore (Protocol)"]
    end

    subgraph RepoLayer["Concrete Repositories (database/repositories/)"]
        BaseRepo["BaseSqlRepository (ABC)"]
        SqlOrgRepo["SqlOrganizationRepository"]
        SqlCatRepo["SqlServiceRepository"]
        SqlCustRepo["SqlCustomerRepository"]
        SqlPersRepo["SqlPersonnelRepository"]
        SqlBookRepo["SqlBookingRepository"]
        SqlNotifRepo["SqlNotificationRepository"]
        SqlIntegRepo["SqlCalendarSyncRepository"]
        SqlAuditRepo["SqlAuditRepository"]
    end

    subgraph ModelLayer["ORM Mapped Entities (database/models/)"]
        BaseModel["Base (DeclarativeBase)"]
        OrgModel["OrganizationRow"]
        CatModel["ServiceRow"]
        CustModel["CustomerRow"]
        PersModel["PersonnelRow / WorkingHoursRow / PersonnelServiceRow"]
        BookModel["BookingRow / DomainOutboxRow"]
        NotifModel["NotificationRow"]
        IntegModel["CalendarSyncRow"]
        AuditModel["AuditLogRow"]
    end

    subgraph DBLayer["PostgreSQL 17 (market_view)"]
        Engine["Engine & Connection Pool (database/engine.py)"]
        DB[("PostgreSQL Storage Engine<br/>EXCLUDE USING gist Double-Booking Guard")]
    end

    OrgService --> OrgStore
    CatService --> CatStore
    CustService --> CustStore
    PersService --> PersStore
    BookService --> BookStore
    NotifService --> NotifStore
    IntegService --> IntegStore
    AuditService --> AuditStore

    SqlOrgRepo -.->|implements| OrgStore
    SqlCatRepo -.->|implements| CatStore
    SqlCustRepo -.->|implements| CustStore
    SqlPersRepo -.->|implements| PersStore
    SqlBookRepo -.->|implements| BookStore
    SqlNotifRepo -.->|implements| NotifStore
    SqlIntegRepo -.->|implements| IntegStore
    SqlAuditRepo -.->|implements| AuditStore

    SqlOrgRepo -->|extends| BaseRepo
    SqlCatRepo -->|extends| BaseRepo
    SqlCustRepo -->|extends| BaseRepo
    SqlPersRepo -->|extends| BaseRepo
    SqlBookRepo -->|extends| BaseRepo
    SqlNotifRepo -->|extends| BaseRepo
    SqlIntegRepo -->|extends| BaseRepo
    SqlAuditRepo -->|extends| BaseRepo

    SqlOrgRepo --> OrgModel
    SqlCatRepo --> CatModel
    SqlCustRepo --> CustModel
    SqlPersRepo --> PersModel
    SqlBookRepo --> BookModel
    SqlNotifRepo --> NotifModel
    SqlIntegRepo --> IntegModel
    SqlAuditRepo --> AuditModel

    OrgModel -->|extends| BaseModel
    CatModel -->|extends| BaseModel
    CustModel -->|extends| BaseModel
    PersModel -->|extends| BaseModel
    BookModel -->|extends| BaseModel
    NotifModel -->|extends| BaseModel
    IntegModel -->|extends| BaseModel
    AuditModel -->|extends| BaseModel

    BaseRepo --> Engine
    Engine --> DB
```

---

## Relational Entity-Relationship Diagram

The PostgreSQL database enforces relational integrity, non-overlapping appointment bounds, and event outbox tracking directly at the schema level:

```mermaid
erDiagram
    organizations ||--o{ services : "owns"
    organizations ||--o{ personnel : "employs"
    organizations ||--o{ bookings : "hosts"
    organizations ||--o{ notifications : "dispatches"
    organizations ||--o{ calendar_syncs : "logs"
    organizations ||--o{ audit_log : "records"
    organizations ||--o{ domain_outbox : "emits"

    personnel ||--o{ working_hours : "operates by"
    personnel ||--o{ schedule_exceptions : "overrides"
    personnel ||--o{ personnel_services : "performs"
    services ||--o{ personnel_services : "assigned to"

    customer_profiles ||--o{ bookings : "reserves"
    services ||--o{ bookings : "booked for"
    personnel ||--o{ bookings : "fulfilled by"

    bookings ||--o{ notifications : "triggers"
    bookings ||--o{ calendar_syncs : "syncs"
    bookings ||--o{ domain_outbox : "records event"

    organizations {
        uuid id PK
        string name
        string timezone
        timestamptz created_at
        timestamptz updated_at
    }

    services {
        uuid id PK
        uuid organization_id FK
        string name
        int duration_minutes
        numeric cost
        string currency
        int version
        boolean active
    }

    personnel {
        uuid id PK
        uuid organization_id FK
        string name
        text bio
    }

    working_hours {
        uuid id PK
        uuid personnel_id FK
        int weekday
        time work_start
        time work_end
    }

    customer_profiles {
        uuid id PK
        string first_name
        string last_name
        string phone UK
        string email
    }

    bookings {
        uuid id PK
        uuid organization_id FK
        uuid customer_id FK
        uuid service_id FK
        uuid personnel_id FK
        timestamptz starts_at
        timestamptz ends_at
        string status
        numeric price_amount
        string price_currency
        int service_version
        timestamptz completed_at
    }

    domain_outbox {
        uuid id PK
        uuid organization_id FK
        string aggregate_type
        uuid aggregate_id
        string event_type
        jsonb payload
        timestamptz occurred_at
        timestamptz published_at
    }

    audit_log {
        uuid id PK
        uuid organization_id FK
        uuid actor_user_id
        string event
        jsonb data
        timestamptz occurred_at
    }
```

---

## Core Modules & Package Layout

The database implementation is organized into domain-partitioned modules under `database/`:

```
database/
├── __init__.py                # Clean public surface re-exporting engine and repositories
├── base.py                    # DeclarativeBase root for ORM entities
├── engine.py                  # SQLAlchemy engine, connection pooling, and SessionFactory
├── repository.py              # Backward-compatibility re-export shim
├── verify.py                  # 8-point automated test suite for persistence & constraints
├── models/                    # ORM mapped models (persistence concerns only)
│   ├── __init__.py            # Aggregated model exports
│   ├── organization.py        # OrganizationRow
│   ├── catalog.py             # ServiceRow
│   ├── personnel.py           # PersonnelRow, PersonnelServiceRow, WorkingHoursRow, ScheduleExceptionRow
│   ├── customer.py            # CustomerRow
│   ├── booking.py             # BookingRow, DomainOutboxRow
│   ├── notification.py        # NotificationRow
│   ├── integration.py         # CalendarSyncRow
│   ├── audit.py               # AuditLogRow
│   └── misc.py                # PortfolioItemRow, PaymentTransactionRow
└── repositories/              # Concrete PostgreSQL repositories
    ├── __init__.py            # Aggregated repository exports
    ├── base.py                # BaseSqlRepository (session lifecycle & transaction context managers)
    ├── organization.py        # SqlOrganizationRepository
    ├── catalog.py             # SqlServiceRepository
    ├── personnel.py           # SqlPersonnelRepository
    ├── customer.py            # SqlCustomerRepository
    ├── booking.py             # SqlBookingRepository
    ├── notification.py        # SqlNotificationRepository
    ├── integration.py         # SqlCalendarSyncRepository
    └── audit.py               # SqlAuditRepository
```

---

## OOP and SOLID Design Principles

### 1. Object-Oriented Programming (OOP)
- **Encapsulation**: Storage details (SQLAlchemy queries, dialect-specific types, connection pooling) are completely encapsulated within repository classes.
- **Inheritance & Abstraction**: All repositories inherit from `BaseSqlRepository`, which provides template context managers:
  - `_session()`: Manages scoped session lifecycles for read queries and resource disposal.
  - `_transaction()`: Wraps operations in `with session.begin():`, ensuring transactional integrity and automatic rollbacks on error.
- **Data Hiding**: ORM mapped classes (`*Row`) remain internal to the `database` package and are never leaked directly into domain entities or HTTP routes.

### 2. SOLID Principles

| Principle | Application in Database Architecture |
|---|---|
| **SRP** (Single Responsibility) | Each file in `database/models/` maps strictly to one domain aggregate. Each repository class in `database/repositories/` handles data access for exactly one domain aggregate. |
| **OCP** (Open / Closed) | The `BaseSqlRepository` provides core session and transaction primitives that are closed for modification but open for extension. New repositories can be added without modifying existing repository code. |
| **LSP** (Liskov Substitution) | Any concrete `Sql*Repository` can be substituted for its corresponding abstract `Store` Protocol defined in `services/*/core.py` without altering service correctness. |
| **ISP** (Interface Segregation) | Repositories implement lean, service-tailored protocols. For example, `OrganizationStore` only requires `add`, `get`, and `list_all`, avoiding bloated monolithic data interfaces. |
| **DIP** (Dependency Inversion) | Domain services (`services/*/core.py`) have **zero dependencies** on SQLAlchemy or PostgreSQL. They depend strictly on typing `Protocol`s. Concrete repositories are instantiated and injected at the application root (`main.py`). |

---

## ACID Transaction Guarantees

The database layer implements rigorous ACID guarantees across all state mutations:

```mermaid
sequenceDiagram
    autonumber
    actor Client
    participant Service as BookingService
    participant Repo as SqlBookingRepository
    participant PG as PostgreSQL (market_view)

    Client->>Service: create_booking(data)
    Service->>Repo: is_occupied(personnel_id, starts_at, ends_at)
    Repo->>PG: SELECT 1 FROM bookings WHERE ... (O(log n) indexed scan)
    PG-->>Repo: false (slot open)
    Repo-->>Service: false

    Service->>Repo: add(booking_id, org_id, ..., initial_status="held")
    activate Repo
    Repo->>PG: BEGIN TRANSACTION
    Repo->>PG: INSERT INTO bookings VALUES (...)
    Repo->>PG: INSERT INTO domain_outbox VALUES (...) [Atomic Outbox Event]
    Note over Repo,PG: GiST EXCLUDE constraint validates non-overlapping interval
    PG-->>Repo: COMMIT TRANSACTION
    deactivate Repo
    Repo-->>Service: booking_dict
    Service-->>Client: Booking (HTTP 201)
```

| ACID Pillar | Implementation & Mechanism |
|---|---|
| **Atomicity** | All mutating operations run inside `with session.begin():`. In `SqlBookingRepository.add()`, both the `BookingRow` and the `DomainOutboxRow` are inserted within the **same database transaction**. If either fails, both are rolled back, eliminating orphan bookings or unrecorded state events. |
| **Consistency** | Database constraints enforce valid domain states at the storage level: foreign keys (`CASCADE` / `RESTRICT`), check constraints (`ck_bookings_range`, `ck_services_cost`), composite unique constraints (`uq_working_hours_day`), and PostgreSQL `EXCLUDE USING gist (personnel_id WITH =, tstzrange(starts_at, ends_at) WITH &&)` guaranteeing zero overlapping bookings. |
| **Isolation** | Repositories operate under PostgreSQL `READ COMMITTED` by default. For state machine transitions (`set_status`, `reschedule`), `SqlBookingRepository` issues `s.get(BookingRow, id, with_for_update=True)` (`SELECT ... FOR UPDATE`), acquiring a pessimistic row lock that prevents concurrent split-brain transitions. |
| **Durability** | Committed transactions are written to PostgreSQL Write-Ahead Logging (WAL) and flushed before acknowledgment, guaranteeing survival across process restarts. |

---

## Modern Query & Scalability Enhancements

### 1. Alembic Version-Controlled Migrations
The relational database schema is versioned and migrated via **Alembic** (`alembic.ini`, `alembic/env.py`, `alembic/versions/`). All database extensions (such as `btree_gist`), tables, composite foreign keys, and exclusion constraints are versioned deterministically, providing zero-downtime evolution and complete rollback capability.

### 2. High-Performance Keyset (Cursor-Based) Pagination
To prevent unbounded table scans and $O(n)$ latency degradation inherent in SQL `OFFSET/LIMIT`, all repository list operations implement **keyset pagination**:
- Uses indexed composite comparisons on `(created_at, id)` (or `occurred_at`/`synced_at` for append-only logs).
- Cursors are serialized as base64-encoded tokens (`<timestamp_iso>|<uuid>`).
- Guarantees $O(\log n)$ retrieval times and immunity against offset page-drift.

### 3. N+1 Elimination via Relational Batch Loading
In `SqlPersonnelRepository`, multi-table relations (weekday working hours and service assignments) are loaded using batched `WHERE personnel_id IN (...)` queries rather than per-row loops. Query overhead is reduced from $O(N)$ to $O(1)$ constant queries (exactly 3 queries for arbitrary page sizes).

### 4. Domain Exception Decoupling (DIP)
Repositories no longer depend on presentation-layer frameworks (`FastAPI.HTTPException`). Instead, repositories raise pure, infrastructure-agnostic domain exceptions (`SlotConflictError`, `NotFoundError`, `ConflictError`, `StateTransitionError`). A centralized exception translation layer in `main.py` maps domain exceptions to appropriate HTTP status codes and JSON payloads.

---

## Verification & Automated Testing

The persistence layer includes an automated verification test suite in `database/verify.py`. It runs 8 end-to-end integration checks against the live PostgreSQL database:

1. **DB Connectivity** — Validates engine connectivity and pool health.
2. **Organization CRUD** — Validates inserting, fetching, and listing organizations.
3. **Service (Catalog) CRUD** — Validates service creation with monetary constraints.
4. **Personnel & Working Hours** — Validates staff creation, composite junction linking to services, batch-loading working hours, and service assignments without N+1 overhead.
5. **Customer Creation** — Validates unique customer profile registration and duplicate conflict resolution (`ConflictError`).
6. **Atomic Booking & Outbox** — Confirms atomic creation of a booking and its corresponding `domain_outbox` event in a single transaction.
7. **Double-Booking Prevention** — Validates that a concurrent overlapping appointment triggers the PostgreSQL `EXCLUDE USING gist` constraint and raises `SlotConflictError` (HTTP 409 Conflict).
8. **State Machine Transitions & Audit Log** — Validates atomic status progression (`held` → `confirmed` → `completed`), blocking illegal transitions with row-level pessimistic locks (`StateTransitionError`), and persistent audit trail recording with multi-tenant filtering.
