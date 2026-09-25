# Database Architecture & Persistence Layer Guide

> **Audience**: Data Engineers & Database Administrators (DBAs)  
> **Storage Engine**: PostgreSQL 16+ (tested on PostgreSQL 18)  
> **Key Extension**: `btree_gist`  
> **Access Layer**: SQLAlchemy 2.0 & `psycopg` (v3)

---

## 1. Minimal Schema of Table Dependencies

The relational model enforces strict multi-tenant partitioning, referential consistency, and schedule integrity at the database engine level.

```mermaid
erDiagram
    organizations ||--o{ services : "owns (CASCADE)"
    organizations ||--o{ personnel : "employs (CASCADE)"
    organizations ||--o{ bookings : "hosts"
    organizations ||--o{ notifications : "dispatches"
    organizations ||--o{ calendar_syncs : "logs"
    organizations ||--o{ audit_log : "records"
    organizations ||--o{ domain_outbox : "emits"
    organizations ||--o{ payment_transactions : "audits (RESTRICT)"
    organizations ||--o{ users : "authenticates (CASCADE)"

    users ||--o{ refresh_tokens : "owns (CASCADE)"
    users ||--o{ password_reset_tokens : "requests (CASCADE)"

    personnel ||--o{ working_hours : "operates by (CASCADE)"
    personnel ||--o{ schedule_exceptions : "overrides (CASCADE)"
    personnel ||--o{ portfolio_items : "showcases (CASCADE)"
    personnel ||--o{ personnel_services : "performs (CASCADE)"
    services ||--o{ personnel_services : "assigned to (CASCADE)"

    customer_profiles ||--o{ bookings : "reserves (RESTRICT)"
    customer_profiles ||--o{ payment_transactions : "pays (RESTRICT)"

    services ||--o{ bookings : "composite FK [org_id, svc_id]"
    personnel ||--o{ bookings : "composite FK [org_id, pers_id]"

    bookings ||--o{ notifications : "triggers (CASCADE)"
    bookings ||--o{ calendar_syncs : "syncs (CASCADE)"
    bookings ||--o{ payment_transactions : "billed for (RESTRICT)"

    organizations {
        uuid id PK
        varchar_200 name
        varchar_100 timezone
        timestamptz created_at
        timestamptz updated_at
    }

    services {
        uuid id PK
        uuid organization_id FK
        varchar_200 name
        int duration_minutes
        numeric_12_2 cost
        varchar_3 currency
        int version
        boolean active
        timestamptz created_at
        timestamptz updated_at
    }

    personnel {
        uuid id PK
        uuid organization_id FK
        varchar_200 name
        text bio
        timestamptz created_at
        timestamptz updated_at
    }

    personnel_services {
        uuid organization_id PK
        uuid personnel_id PK
        uuid service_id PK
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
        varchar_100 first_name
        varchar_100 last_name
        varchar_32 phone UK
        varchar_320 email
        timestamptz created_at
        timestamptz updated_at
    }

    bookings {
        uuid id PK
        uuid organization_id FK
        uuid customer_id FK
        uuid service_id FK
        uuid personnel_id FK
        timestamptz starts_at
        timestamptz ends_at
        varchar_20 status
        numeric_12_2 price_amount
        varchar_3 price_currency
        int service_version
        timestamptz completed_at
        timestamptz created_at
        timestamptz updated_at
    }

    domain_outbox {
        uuid id PK
        uuid organization_id FK
        varchar_80 aggregate_type
        uuid aggregate_id
        varchar_120 event_type
        jsonb payload
        timestamptz occurred_at
        timestamptz published_at
    }

    notifications {
        uuid id PK
        uuid organization_id FK
        uuid booking_id FK
        varchar_100 kind
        varchar_50 channel
        varchar_20 status
        timestamptz created_at
    }

    calendar_syncs {
        uuid id PK
        uuid booking_id FK
        uuid organization_id FK
        varchar_100 action
        timestamptz synced_at
    }

    audit_log {
        uuid id PK
        uuid organization_id FK
        varchar_100 event
        jsonb data
        timestamptz occurred_at
    }

    payment_transactions {
        uuid id PK
        uuid booking_id FK
        uuid customer_id FK
        uuid organization_id FK
        numeric_12_2 amount
        varchar_3 currency
        varchar_20 status
        varchar_255 idempotency_key UK
        varchar_255 provider_reference
        timestamptz created_at
    }

    users {
        uuid id PK
        uuid organization_id FK
        varchar_320 email UK
        varchar_200 hashed_password
        varchar_20 role
        boolean is_active
        timestamptz last_login_at
        timestamptz created_at
        timestamptz updated_at
    }

    refresh_tokens {
        uuid id PK
        uuid user_id FK
        varchar_200 token_hash
        timestamptz expires_at
        boolean revoked
        timestamptz created_at
    }

    password_reset_tokens {
        uuid id PK
        uuid user_id FK
        varchar_200 token_hash
        timestamptz expires_at
        boolean used
        timestamptz created_at
    }
```

---

## 2. Core Moments of Database Structure & Design

### 2.1 Multi-Tenant Integrity & Composite Foreign Keys
- **Organization Hierarchy**: `organizations` is the tenant boundary root. All business resources (`services`, `personnel`, `bookings`, `notifications`, `audit_log`, `domain_outbox`) are scoped by `organization_id`.
- **Composite Foreign Key Enforcement**:
  Cross-tenant booking corruption is prevented at the schema level by composite foreign keys in `bookings`:
  ```sql
  CONSTRAINT bookings_organization_id_service_id_fkey 
    FOREIGN KEY (organization_id, service_id) 
    REFERENCES services (organization_id, id),

  CONSTRAINT bookings_organization_id_personnel_id_fkey 
    FOREIGN KEY (organization_id, personnel_id) 
    REFERENCES personnel (organization_id, id)
  ```
  It is physically impossible for a booking in Tenant A to reference a service or staff member belonging to Tenant B.

### 2.2 Storage-Level Double-Booking Guard (`EXCLUDE USING gist`)
The database eliminates race conditions for appointment slots using a PostgreSQL exclusion constraint backed by the `btree_gist` extension:

```sql
ALTER TABLE bookings ADD CONSTRAINT ex_bookings_personnel_active_overlap
EXCLUDE USING gist (
    personnel_id WITH =,
    tstzrange(starts_at, ends_at, '[)') WITH &&
)
WHERE (status IN ('held', 'confirmed'));
```
- **Guaranteed Isolation**: Even if two concurrent requests bypass application availability checks simultaneously, PostgreSQL serializes the index check and raises an `ExclusionViolation` on the second transaction, which the repository cleanly translates to `SlotConflictError` (HTTP 409).
- **Cancelled/Completed Exemption**: Bookings transitioned to `cancelled` or `completed` no longer lock the range interval.

### 2.3 Transactional Outbox Pattern (CDC & Event Streaming Ready)
To ensure reliable event propagation without dual-write inconsistency:
- When a booking state changes, the application writes the `BookingRow` and a `DomainOutboxRow` **in the same database transaction**:
  ```python
  with self._transaction() as s:
      s.add(row)
      s.add(outbox)
      s.flush()
  ```
- **Data Engineering Utility**: `domain_outbox` acts as an event stream table, ready for Change Data Capture (CDC) via Debezium, Kafka Connect, or outbox relay pollers with zero risk of phantom events.

### 2.4 Indexing & Keyset Pagination Strategy
To guarantee $O(\log n)$ performance and eliminate the $O(n)$ latency of SQL `OFFSET`:
- **Temporal & Tenant Indexes**:
  - `ix_bookings_org_start`: `(organization_id, starts_at)`
  - `ix_bookings_personnel_start`: `(personnel_id, starts_at)`
  - `ix_bookings_customer_start`: `(customer_id, starts_at)`
  - `ix_outbox_pending`: `(published_at, occurred_at)`
  - `ix_notifications_org_created`: `(organization_id, created_at)`
  - `ix_audit_org_occurred`: `(organization_id, occurred_at)`
- **Covering & Query Optimization Indexes**:
  - `ix_bookings_active_personnel_window`: `(personnel_id, starts_at, ends_at) WHERE status IN ('held', 'confirmed')` (Index Only Scan for availability checks)
  - `ix_bookings_org_created_id`: `(organization_id, created_at, id)` (Sort elimination for booking pagination)
  - `ix_personnel_org_created_id`: `(organization_id, created_at, id)` (Sort elimination for personnel pagination)
  - `ix_services_org_created_id`: `(organization_id, created_at, id)` (Sort elimination for catalog pagination)
  - `ix_personnel_services_service_id`: `(service_id)` and `(service_id, personnel_id)` (Eligible personnel lookup)
  - `ix_refresh_tokens_hash`: `(token_hash)` UNIQUE (O(1) auth refresh verification)
  - `ix_password_reset_tokens_hash`: `(token_hash)` UNIQUE (O(1) password reset lookup)
- **Keyset Query Predicate**:
  ```sql
  SELECT * FROM bookings
  WHERE organization_id = :org_id
    AND (created_at > :cursor_ts OR (created_at = :cursor_ts AND id > :cursor_id))
  ORDER BY created_at ASC, id ASC
  LIMIT :limit + 1;
  ```

### 2.5 Table-Level Check Constraints & Invariants
- `ck_bookings_range`: `starts_at < ends_at`
- `ck_bookings_price`: `price_amount >= 0`
- `ck_bookings_status`: `status IN ('held','confirmed','cancelled','completed')`
- `ck_working_hours_range`: `work_start < work_end`
- `ck_working_hours_weekday`: `weekday >= 0 AND weekday <= 6`
- `ck_services_duration`: `duration_minutes > 0`
- `ck_services_cost`: `cost >= 0`

---

## 3. Migration Pipeline & Schema Operations

Schema migrations are tracked and executed using **Alembic**:

### Core Migration Commands:
```bash
# Check current migration status
alembic current

# Apply all pending migrations to head
alembic upgrade head

# Rollback one migration
alembic downgrade -1

# Generate a new autodetected migration
alembic revision --autogenerate -m "add_table_or_column"
```

### Automated Verification:
Run the live integration verification suite:
```bash
python -m database.verify
```
Runs the 9-point verification suite checking connectivity, multi-table CRUD, atomic outbox persistence, composite FK validity, double-booking exclusion, pessimistic locking, and user authentication with bcrypt password hashing.
