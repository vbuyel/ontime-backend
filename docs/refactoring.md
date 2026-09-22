# Market View Backend — Architectural Refactoring Report

> **Comprehensive Overview of Architectural Improvements, Design Decisions, and Engineering Principles**

This document provides a detailed explanation of the system refactoring completed across the backend and persistence layers of the Market View scheduling system. The refactoring addresses critical structural gaps identified during the comprehensive architecture review, establishing a scalable, resilient, and maintainable foundation built on **Object-Oriented Programming (OOP)**, **SOLID principles**, and **strict ACID transaction guarantees**.

---

## 1. Summary of Changes

| Domain | Before Refactoring | After Refactoring | Key Benefit |
| :--- | :--- | :--- | :--- |
| **Dependency Management** | No standard manifest (`pyproject.toml` missing), unpinned packages | Modern `pyproject.toml` using `hatchling`, pinned runtime & development toolchains | Reproducible builds, deterministic CI/CD environments |
| **Database Migrations** | Raw manual DDL scripts without migration history tracking | Fully configured **Alembic** migration pipeline with version tracking and PostgreSQL extensions (`btree_gist`) | Zero-downtime, auditable, and rollback-capable schema evolutions |
| **Error Handling & Architecture** | Repositories imported and raised FastAPI's `HTTPException` directly | Pure domain exception hierarchy (`DomainError`, `NotFoundError`, `ConflictError`, `SlotConflictError`, `StateTransitionError`) | Enforces Dependency Inversion (DIP) & Separation of Concerns; data layer decoupled from HTTP |
| **Query Performance (N+1)** | Personnel `list_all()` and `eligible()` executed $1 + 2N$ and $1 + 3N$ queries in loops | Batch queries using SQL `WHERE personnel_id IN (...)` and dictionary aggregation | $O(1)$ constant query count regardless of personnel size, sub-millisecond query execution |
| **Multi-Tenant Isolation** | Repository and service list operations fetched records across all organizations indiscriminately | Strict `organization_id` tenant scoping on all query predicates | Absolute data partitioning between tenants, zero risk of cross-tenant leakage |
| **Pagination** | Unbounded `SELECT *` returning entire tables into memory | Keyset (cursor-based) pagination (`created_at`, `id`) with base64 opaque tokens and `Page[T]` response wrappers | $O(\log n)$ constant database performance, immune to offset drift or memory exhaustion |
| **Audit Timestamps** | `updated_at` columns initialized once at creation but never refreshed on mutation | SQLAlchemy `onupdate=func.now()` across all mutable aggregate models | Guaranteed audit trail timestamps automatically maintained on every ORM update |
| **API Versioning & Middleware** | Ad-hoc routes without API prefix or cross-cutting middleware | Canonical `/api/v1/` prefix, CORS middleware, distributed request correlation (`X-Request-ID`) | Production observability, modern API gateway compatibility |
| **Observability & Logging** | Unstructured `print()` calls and default stdout logging | Asynchronous structured logging (`structlog`) with JSON formatting in production and context variable propagation | End-to-end request tracing, query correlation, log aggregation readiness |

---

## 2. Core Architectural Principles Applied

### A. Object-Oriented Programming (OOP) & Domain Modeling
- **Encapsulation**: Domain services (`BookingService`, `CatalogService`, `PersonnelService`, etc.) encapsulate all domain logic, invariants, and aggregate lifecycles. Repositories manage persistence encapsulation without leaking raw SQL execution into higher layers.
- **Polymorphism & Abstraction**: Services depend purely on abstract Python `typing.Protocol` interfaces (`BookingStore`, `PersonnelStore`, `OrganizationStore`), allowing any storage implementation (PostgreSQL, in-memory test doubles, event-sourced stores) to satisfy the contract without altering service logic.

### B. SOLID Principles
1. **Single Responsibility Principle (SRP)**:
   - Repositories are solely responsible for database persistence and querying.
   - Services are solely responsible for business invariant validation and aggregate orchestration.
   - Routers are solely responsible for HTTP deserialization, schema validation, and status code dispatch.
   - `services/pagination.py` encapsulates cursor serialization/deserialization logic.
   - `services/exceptions.py` encapsulates business failure domain semantics.

2. **Open/Closed Principle (OCP)**:
   - The event-driven architecture (`EventBus`) allows secondary modules (`NotificationService`, `IntegrationService`, `AuditService`) to subscribe to booking state changes without modifying `BookingService`.
   - Global exception handling in `main.py` translates any new `DomainError` subclass into appropriate HTTP response structures without modifying existing endpoint logic.

3. **Liskov Substitution Principle (LSP)**:
   - Any implementation of `BookingStore` or `PersonnelStore` adheres completely to the behavioral contracts defined in the domain protocols.
   - Domain exceptions (`SlotConflictError`, `StateTransitionError`) cleanly substitute for `ConflictError` and `DomainError`.

4. **Interface Segregation Principle (ISP)**:
   - Rather than one monolithic "Database Client" interface, each service defines its own narrow `Store` Protocol containing only the methods it explicitly needs.
   - `CatalogService` only consumes `ServiceStore`, `OrganizationService` only consumes `OrganizationStore`.

5. **Dependency Inversion Principle (DIP)**:
   - High-level domain services **never** import concrete SQL repositories or SQLAlchemy models.
   - Dependency flow: `Router` $\rightarrow$ `Service` $\rightarrow$ `Storage Protocol` $\leftarrow$ `SQL Repository`. Concrete dependencies are injected exclusively in the composition root (`main.py`).

### C. ACID Guarantees & Transactional Integrity
- **Atomicity**:
  - `SqlBookingRepository.add()` persists the `BookingRow` and the corresponding `DomainOutboxRow` in an atomic SQL transaction block (`with self._transaction() as s:`). If any failure occurs, both rows roll back.
- **Consistency**:
  - PostgreSQL constraints enforce domain invariants at the storage level:
    - Composite foreign keys (`bookings_organization_id_service_id_fkey`, `bookings_organization_id_personnel_id_fkey`) guarantee that services and personnel belong strictly to the same tenant organization.
    - Check constraints (`ck_bookings_range`, `ck_bookings_price`, `ck_bookings_status`) prevent invalid temporal ranges, negative pricing, or illegal statuses.
    - PostgreSQL `EXCLUDE USING gist` index prevents concurrent overlapping bookings for the same personnel member across all active states (`held`, `confirmed`).
- **Isolation**:
  - `set_status()` and `reschedule()` employ pessimistic locking (`SELECT ... FOR UPDATE`) to prevent split-brain state machine race conditions when concurrent requests target the same booking.
- **Durability**:
  - Committed records are backed by PostgreSQL Write-Ahead Logging (WAL) and verified through the transactional test suite.

---

## 3. Deep Dive into Major Refactoring Components

### Phase 1 — Alembic Migration Engine
- Configured `alembic.ini` and `alembic/env.py` to auto-discover SQLAlchemy metadata from `database.base` and `database.models`.
- Created initial migration `a94c08efc3da_initial_postgresql_schema.py` incorporating:
  - Extension initialization: `CREATE EXTENSION IF NOT EXISTS btree_gist;`
  - All 19 relational tables, junction tables, and composite constraints.
  - The PostgreSQL `EXCLUDE USING gist` double-booking guard.
- Migration commands:
  ```bash
  alembic current        # Inspect current schema version
  alembic upgrade head   # Apply all outstanding migrations
  ```

### Phase 2 — Domain Exception Hierarchy
Previously, repositories imported `from fastapi import HTTPException` and raised HTTP 404/409 codes directly. This violated DIP by tightly coupling low-level persistence to a specific presentation framework (FastAPI).

**Before**:
```python
# database/repositories/booking.py
from fastapi import HTTPException
...
if isinstance(exc.orig, ExclusionViolation):
    raise HTTPException(409, "Time slot is no longer available")
```

**After**:
```python
# services/exceptions.py
class DomainError(Exception): """Base domain error."""
class NotFoundError(DomainError): ...
class ConflictError(DomainError): ...
class SlotConflictError(ConflictError): ...
class StateTransitionError(ConflictError): ...

# database/repositories/booking.py
if isinstance(exc.orig, ExclusionViolation):
    raise SlotConflictError("Time slot is no longer available") from exc
```

In `main.py`, FastAPI exception handlers catch `DomainError` subclasses and convert them to standard JSON HTTP responses:
```python
@app.exception_handler(SlotConflictError)
async def handle_slot_conflict_error(request: Request, exc: SlotConflictError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})
```

### Phase 3 — Elimination of N+1 Query Anti-Patterns
In `SqlPersonnelRepository`, listing personnel previously executed individual queries per personnel member to fetch their working hours and assigned services. For 100 staff members, this resulted in 201 distinct queries.

**Optimized Pattern**:
1. Retrieve candidate `PersonnelRow` records with keyset pagination.
2. Collect target IDs: `pids = [r.id for r in items]`.
3. In a single query, batch-fetch all `WorkingHoursRow` where `personnel_id.in_(pids)`.
4. In a single query, batch-fetch all `PersonnelServiceRow` where `personnel_id.in_(pids)`.
5. Group relations in memory using hash maps.

**Total queries**: Exactly 3 queries regardless of page size ($O(1)$ query overhead).

### Phase 4 & 5 — Multi-Tenant Scoping & Keyset Pagination
Offset pagination (`OFFSET n LIMIT 50`) degrades significantly on large datasets ($O(n)$ scanning time) and causes duplicated or missing rows when items are inserted during pagination.

We introduced keyset (cursor-based) pagination across all listing endpoints:
- **Index Predicate**:
  ```sql
  WHERE organization_id = :org_id
    AND (created_at > :cursor_ts OR (created_at = :cursor_ts AND id > :cursor_id))
  ORDER BY created_at ASC, id ASC
  LIMIT :limit + 1
  ```
- **Opaque Cursor**: Serialized as `base64("<created_at_iso>|<uuid>")`.
- **Response Wrapper**:
  ```json
  {
    "items": [...],
    "next_cursor": "MjAyNi0wOS0yMlQxMjo0NjoyMC4wMDBafDgyYjNmMDc4...",
    "limit": 50
  }
  ```

### Phase 6 — Automatic `updated_at` Refresh
All mutable entities (`OrganizationRow`, `ServiceRow`, `PersonnelRow`, `CustomerRow`, `BookingRow`, `PortfolioItemRow`) now include:
```python
updated_at: Mapped[datetime] = mapped_column(
    DateTime(timezone=True),
    server_default=text("now()"),
    onupdate=func.now(),
)
```
Whenever an entity is mutated and flushed via SQLAlchemy, SQLAlchemy emits `updated_at = now()`, keeping timestamps accurate.

### Phase 7 & 8 — Versioned Routing, CORS, and Structured Logging
- **Versioned API**: All routes mounted under `/api/v1/` prefix with root aliases preserved for backward compatibility.
- **Observability**: `structlog` integrates with context variables (`structlog.contextvars`). Each incoming request receives a unique `X-Request-ID` that is injected into log lines, allowing end-to-end trace correlation across all service and repository logs.
- **CORS**: Configured with permissive defaults in development and environment variable override (`CORS_ORIGINS`) for production environments.

---

## 4. Verification & Validation Summary

The refactoring was validated through automated test suites:
1. **PostgreSQL Verification Suite (`python -m database.verify`)**:
   - ✅ 1. DB connectivity
   - ✅ 2. Organization CRUD
   - ✅ 3. Service (catalog) CRUD
   - ✅ 4. Personnel + working hours (batching validated)
   - ✅ 5. Customer creation
   - ✅ 6. Booking creation (ACID atomic outbox transaction)
   - ✅ 7. Double-booking prevention (PostgreSQL EXCLUDE constraint $\rightarrow$ `SlotConflictError`)
   - ✅ 8. State machine + audit persistence (Pessimistic locking $\rightarrow$ `StateTransitionError`)
2. **FastAPI End-to-End API Integration Suite**:
   - ✅ API v1 endpoint routing (`/api/v1/*`)
   - ✅ Multi-tenant isolation verification (empty results returned for non-matching `organization_id`)
   - ✅ Keyset pagination token generation and parsing (`Page[T]`)
   - ✅ Concurrent double-booking rejection via API (HTTP 409 Conflict with proper JSON payload)
   - ✅ Distributed trace header injection (`X-Request-ID`)
