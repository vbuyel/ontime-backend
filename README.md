# Market View Backend

High-performance, scalable appointment scheduling engine built with Python 3.13+, FastAPI, SQLAlchemy 2.0, PostgreSQL, and Pydantic v2. Built adhering to OOP, SOLID, and ACID principles.

---

## Architecture Highlights

- **Hexagonal / Layered Architecture**: Presentation (`api/v1/`) $\rightarrow$ Domain Services (`services/`) $\rightarrow$ Storage Protocols (DIP/ISP) $\rightarrow$ Persistence Repositories (`database/repositories/`).
- **ACID Double-Booking Guard**: Eliminates slot conflicts at the PostgreSQL storage engine level via an `EXCLUDE USING gist` exclusion constraint, supplemented with `SELECT FOR UPDATE` pessimistic locks during state transitions.
- **Transactional Outbox Pattern**: Commits booking state updates and outbox events in a single atomic SQL transaction block.
- **Keyset (Cursor-Based) Pagination**: $O(\log n)$ indexed pagination (`Page[T]`) across all collection endpoints with base64 tokens.
- **Unified API Routing**: Clean separation of HTTP routing under `api/v1/` utilizing FastAPI `Depends()` for dependency injection.
- **Observability**: Structured logging with `structlog` and end-to-end request tracing via `X-Request-ID` correlation middleware.

---

## Prerequisites

- **Python**: 3.13 or newer
- **PostgreSQL**: 15+ (with `btree_gist` extension support)
- **Git**

---

## Quick Setup Guide

### 1. Clone & Navigate to Repository

```bash
git clone <repo-url>
cd market-view-backend
```

### 2. Create and Activate Virtual Environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install Dependencies

Install the package in editable mode with development dependencies:

```bash
pip install --upgrade pip
pip install -e ".[dev]"
```

### 4. Configure Environment Variables

Create a `.env` file in the project root:

```env
# Database Connection (PostgreSQL with psycopg3 driver)
DATABASE_URL=postgresql+psycopg://localhost/market_view

# Environment: "development" (pretty logs) or "production" (JSON logs)
APP_ENV=development

# CORS Allowed Origins (comma-separated or * for development)
CORS_ORIGINS=*
```

### 5. Setup PostgreSQL Database

1. Ensure your PostgreSQL service is running:
   ```bash
   # macOS (Homebrew example):
   brew services start postgresql@18
   ```

2. Create the database:
   ```bash
   createdb market_view
   ```

3. Enable the required `btree_gist` extension (if not already enabled):
   ```bash
   psql -d market_view -c "CREATE EXTENSION IF NOT EXISTS btree_gist;"
   ```

### 6. Apply Database Migrations

Run all Alembic migrations to construct the 19-table schema and constraints:

```bash
alembic upgrade head
```

Verify migration status:

```bash
alembic current
```

---

## Running the Application

Start the local development server with automatic reload:

```bash
uvicorn main:app --reload --port 8000
```

Once running, access the following endpoints:

| Endpoint | Description | URL |
|---|---|---|
| **Interactive API Docs** | Swagger UI documentation | [http://localhost:8000/docs](http://localhost:8000/docs) |
| **ReDoc UI** | Alternative API documentation | [http://localhost:8000/redoc](http://localhost:8000/redoc) |
| **API Base URL** | Unified API v1 root | `http://localhost:8000/api/v1` |
| **Health Check** | API health and version status | [http://localhost:8000/api/v1/health](http://localhost:8000/api/v1/health) |

---

## Testing & Verification

Run the automated 8-point PostgreSQL verification suite (tests database connectivity, CRUD, ACID outbox events, double-booking exclusion constraints, and pessimistic state transitions):

```bash
python -m database.verify
```

Verify Python bytecode and syntax across all modules:

```bash
python -m compileall -q .
```

---

## Project Structure

```text
market-view-backend/
├── api/                       # Presentation Layer (HTTP)
│   ├── v1/                    # Unified API v1 Routers & Dependencies
│   │   ├── router.py          # Aggregator mounting all domain routes
│   │   ├── dependencies.py    # FastAPI Depends() providers
│   │   └── *.py               # Domain-specific endpoint handlers
│   └── __init__.py
├── database/                  # Concrete Persistence Layer
│   ├── models/                # SQLAlchemy 2.0 ORM Declarative Models
│   ├── repositories/          # Concrete Sql*Repository implementations
│   ├── engine.py              # Engine setup & SessionFactory connection pool
│   └── verify.py              # 8-point automated PostgreSQL test suite
├── services/                  # Pure Domain & Application Services
│   ├── <domain>/              # Modular domain packages (no monolithic core.py):
│   │   ├── models.py          # Pure Pydantic domain models & schemas
│   │   ├── protocols.py       # Decoupled storage Protocols (DIP / ISP)
│   │   ├── service.py         # Pure business logic Service class
│   │   └── __init__.py        # Public domain exports
│   ├── shared/                # EventBus & DomainEvent abstractions
│   ├── exceptions.py          # Pure domain exception hierarchy
│   ├── pagination.py          # Keyset pagination utilities (Page[T])
│   └── logging.py             # Structlog configuration & factory
├── alembic/                   # Database migration engine
│   └── versions/              # Version-controlled schema revisions
├── docs/                      # Technical documentation
│   ├── backend_architecture.md# Backend Developer Guide (DIP, layers, extension guide)
│   ├── database_architecture.md# Data Engineer Guide (19-table ERD, composite keys)
│   └── api.md                 # Frontend Integration Guide (sequence flows, endpoints)
├── main.py                    # Composition Root & FastAPI Application factory
├── pyproject.toml             # Project build configuration & dependencies
└── README.md                  # Setup & Project Overview
```

---

## Documentation

Comprehensive documentation for different roles is located in [`docs/`](docs/):

- [**Backend Architecture Guide**](docs/backend_architecture.md) — For backend developers. Details hexagonal architecture, Dependency Inversion, state machines, and how to add new domain services.
- [**Database Architecture Guide**](docs/database_architecture.md) — For data engineers. Contains the 19-table Mermaid ERD, composite foreign keys, outbox schema, and indexing strategies.
- [**API Specification Guide**](docs/api.md) — For frontend developers. Contains the booking sequence flow, keyset pagination envelope, error specifications, and full endpoint references.

---

## Git Workflow & Branching Guidelines

- `main` — **Production ONLY**. Do NOT merge development branches directly here.
- `dev` — **Active development branch** with workable code (Beta/Demo).
- `your-branch` — Feature or fix branch created from `dev`.

### Starting a New Task
1. Switch to `dev` and pull latest changes:
   ```bash
   git checkout dev
   git pull origin dev
   ```
2. Create your task branch:
   ```bash
   git checkout -b feature/your-task-name
   ```

### Completing a Task
1. **Verify your code works**:
   ```bash
   python -m database.verify
   python -m compileall -q .
   ```
2. Push your branch and open a **Pull Request** targeting `dev`:
   ```bash
   git push origin feature/your-task-name
   ```
