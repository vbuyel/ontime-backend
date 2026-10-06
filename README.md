# On Time Backend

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
cd on-time-backend
```

### 2. Create and Activate Virtual Environment

```bash
# uv creates .venv automatically; activate only if you want to (source .venv/bin/activate)
```

### 3. Install Dependencies

Dependencies are declared in `pyproject.toml` and locked in `uv.lock` (single source of truth). Install [uv](https://docs.astral.sh/uv/), then:

```bash
uv sync            # runtime + dev dependencies into .venv
uv sync --no-dev   # runtime only (what the Dockerfile does)
uv lock            # re-lock after editing pyproject.toml
```

### 4. Configure Environment Variables

Copy the example environment configuration to `.env` in the project root:

```bash
cp .env.example .env
```

Default configuration in `.env`:

```env
# Database Connection (PostgreSQL with psycopg3 driver)
DATABASE_URL=postgresql+psycopg://localhost/on_time

# Environment: "development" (pretty logs) or "production" (JSON logs)
APP_ENV=development

# Required, >= 32 chars (python -c "import secrets; print(secrets.token_urlsafe(48))")
SECRET_KEY=

# CORS Allowed Origins (comma-separated explicit origins; "*" is rejected)
CORS_ORIGINS=http://localhost:3000
```

> See [Database Connection & Access](#database-connection--access) below for credential formats, Docker setup, and GUI client configurations.

### 5. Running with Docker Compose (Recommended)

Run the backend and database containers with resource limits (RAM: **8 GB**, Storage: **200 MB**):

```bash
# Build and start services in the background
docker compose up -d

# Check service health and status
docker compose ps

# View live container logs
docker compose logs -f

# Verify resource limits
docker stats --no-stream
```

`docker compose up` starts `db`, `mailpit`, a one-shot `migrate` (Alembic), `backend` (API) and `worker`. The worker is a separate process (`python -m workers`) that runs the outbox relay, the e-mail queue and scheduled jobs (hold expiry, reminders, token cleanup); run it alongside the API when developing manually. Health probes: `/api/v1/health/live` and `/api/v1/health/ready` (503 when the database is down).

---

### 6. Manual Setup (Alternative)

1. Ensure your PostgreSQL service is running:
   ```bash
   # macOS (Homebrew example):
   brew services start postgresql@18
   ```

2. Create the database:
   ```bash
   createdb on_time
   ```

3. Enable the required `btree_gist` extension (if not already enabled):
   ```bash
   psql -d on_time -c "CREATE EXTENSION IF NOT EXISTS btree_gist;"
   ```

### 6. Apply Database Migrations

Run all Alembic migrations to construct the 17-table schema and constraints:

```bash
alembic upgrade head
```

Verify migration status:

```bash
alembic current
```

---

## Database Connection & Access

### 1. Connection String (`DATABASE_URL`) Format

The application uses **SQLAlchemy 2.0** with the **Psycopg 3** driver. The URL format is:

```text
postgresql+psycopg://[username]:[password]@[host]:[port]/[database][?parameters]
```

> [!IMPORTANT]
> Always specify `postgresql+psycopg://` as the dialect prefix. Omitting `+psycopg` causes SQLAlchemy to default to `psycopg2`, which will fail if psycopg2 is not installed.

#### Common Connection URL Examples

| Setup / Environment | `DATABASE_URL` Example | Notes |
|---|---|---|
| **Local Peer / Socket (macOS Homebrew)** | `postgresql+psycopg://localhost/on_time` | Connects via current OS user, no password needed |
| **Local with Password / Port 5432** | `postgresql+psycopg://postgres:postgres@localhost:5432/on_time` | Standard Postgres credentials on default port |
| **Docker Container** | `postgresql+psycopg://postgres:postgres@127.0.0.1:5432/on_time` | Port 5432 exposed to host |
| **Cloud / Managed PostgreSQL (SSL)** | `postgresql+psycopg://user:password@host.example.com:5432/on_time?sslmode=require` | Encrypted SSL connection (e.g., RDS, Neon, Supabase) |

---

### 2. Connecting via CLI (`psql`)

Connect directly to the database via terminal:

- **Local socket / peer authentication (macOS default):**
  ```bash
  psql -d on_time
  ```

- **Using host, port, and username:**
  ```bash
  psql -h localhost -p 5432 -U postgres -d on_time
  ```

- **Using full connection URI:**
  ```bash
  # Local peer
  psql "postgresql://localhost/on_time"

  # With credentials
  psql "postgresql://postgres:postgres@localhost:5432/on_time"
  ```

- **Inside Docker container:**
  ```bash
  docker exec -it on-time-postgres psql -U postgres -d on_time
  ```

---

### 3. Connecting via Database GUI Tools

You can inspect tables, composite foreign keys, constraints, and outbox events using tools like **TablePlus**, **DBeaver**, **DataGrip**, or **pgAdmin**:

| Parameter | Recommended Value | Notes |
|---|---|---|
| **Host** | `localhost` or `127.0.0.1` | Remote hostname if using cloud database |
| **Port** | `5432` | Default PostgreSQL port |
| **Database** | `on_time` | Target database name |
| **User** | `postgres` *(or your macOS username)* | PostgreSQL role with access to `on_time` |
| **Password** | *(your postgres password)* | Leave blank if using peer/socket authentication |
| **SSL Mode** | `disable` or `prefer` | Use `require` or `verify-full` for cloud instances |

> [!TIP]
> When importing or connecting via URL in GUI tools, use the standard PostgreSQL URI: `postgresql://postgres:postgres@localhost:5432/on_time` (without the `+psycopg` SQLAlchemy dialect prefix).

---

### 4. Application Connection & Pool Management

The backend manages database connections through SQLAlchemy's engine and session factory defined in [`database/engine.py`](database/engine.py):

```python
from database.engine import SessionFactory, engine

# Execute within an ACID-compliant session context
with SessionFactory() as session:
    # Operations are automatically scoped to this session
    # session.commit() or session.rollback()
    pass
```

#### Pool Configuration Details:
- **`pool_size=5`**: Maintains 5 persistent connections per worker.
- **`max_overflow=10`**: Permits up to 10 additional burst connections under load.
- **`pool_pre_ping=True`**: Transparently tests connection liveness before checkout to prevent stale socket errors.
- **`isolation_level="READ COMMITTED"`**: Default PostgreSQL isolation level, leveraged alongside exclusion constraints (`EXCLUDE USING gist`) and pessimistic row-level locks (`SELECT FOR UPDATE`).

---

### 5. Verifying Database Connectivity

Test that the database is reachable and operational:

1. **Quick Python connectivity check:**
   ```bash
   python -c "from database.engine import engine; conn = engine.connect(); print('Connected to PostgreSQL successfully!'); conn.close()"
   ```

2. **Run full automated verification suite:**
   ```bash
   python -m database.verify
   ```
   Runs the 9-point automated test suite verifying connectivity, CRUD, foreign key integrity, double-booking exclusion constraints, transactional outbox persistence, and user authentication with bcrypt password hashing.

---

### 6. Alternative: Running PostgreSQL via Docker

If you prefer running PostgreSQL in a Docker container instead of a local native service:

1. **Start PostgreSQL 16 container:**
   ```bash
   docker run -d \
     --name on-time-postgres \
     -e POSTGRES_DB=on_time \
     -e POSTGRES_USER=postgres \
     -e POSTGRES_PASSWORD=postgres \
     -p 5432:5432 \
     postgres:16-alpine
   ```

2. **Enable the required `btree_gist` extension:**
   ```bash
   docker exec -it on-time-postgres psql -U postgres -d on_time -c "CREATE EXTENSION IF NOT EXISTS btree_gist;"
   ```

3. **Set your `.env` connection string:**
   ```env
   DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/on_time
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
| **Health Check** | API health and version status | [http://localhost:8000/api/v1/health/ready](http://localhost:8000/api/v1/health/ready) |
| **AI Camera WebSocket** | Live frame stream (no JWT) | `ws://localhost:8000/stream` |
| **AI Camera health** | Pipeline mode (`passthrough` / `styled`) | [http://localhost:8000/camera/health](http://localhost:8000/camera/health) |

### AI Camera (frontend live stream)

The OnTime frontend AI Camera (`public/ai-camera/index.html`) connects to:

```text
ws://localhost:8000/stream
```

Set in `ontime-frontend` (optional override):

```env
VITE_AI_CAMERA_WS_URL=ws://localhost:8000/stream
```

**Message contract (JSON):**

- Client → server (~12 FPS): `{ "image": "<base64 jpeg>", "prompt": "<style>" }`
  - `image` accepts bare base64 or a `data:image/jpeg;base64,...` data-URL
  - `prompt` may be empty
- Server → client: `{ "image": "<base64 jpeg>" }`

No auth / JWT on `/stream`. REST `/api/v1/ai/...` is unchanged.

Docker Compose installs the `realtime-camera` group (OpenCV + Gemini, **no torch** —
CUDA wheels previously filled Docker Desktop disk). Set `GOOGLE_API_KEY` in `.env`:

```bash
# If a previous torch build failed with "no space left on device", free space first:
docker builder prune -af && docker system prune -af

docker compose up -d --build
curl http://localhost:8000/camera/health
# expect: "mode": "styled", "gemini_configured": true
```

Frontend: `ws://localhost:8000/stream` (or `VITE_AI_CAMERA_WS_URL`).

Local (non-Docker) styled frames:

```bash
uv sync --group realtime-camera
```

Smoke test (no external tools required):

```bash
PYTHONPATH=. python scripts/smoke_ai_camera_ws.py
# or against a live server:
PYTHONPATH=. python scripts/smoke_ai_camera_ws.py --url ws://localhost:8000/stream
```

---

## Testing & Verification

Run the automated 9-point PostgreSQL verification suite (tests database connectivity, CRUD, ACID outbox events, double-booking exclusion constraints, pessimistic state transitions, and user auth with bcrypt hashing):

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
on-time-backend/
├── api/                       # Presentation Layer (HTTP)
│   ├── router.py              # Aggregator mounting all domain routes
│   ├── dependencies.py        # FastAPI Depends() providers
│   ├── v1/                    # Unified API v1 Endpoints
│   │   └── *.py               # Domain-specific endpoint handlers
│   └── __init__.py
├── database/                  # Concrete Persistence Layer
│   ├── models/                # SQLAlchemy 2.0 ORM Declarative Models
│   ├── repositories/          # Concrete Sql*Repository implementations
│   ├── engine.py              # Engine setup & SessionFactory connection pool
│   └── verify.py              # 9-point automated PostgreSQL test suite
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
│   ├── database_architecture.md# Data Engineer Guide (17-table ERD, composite keys)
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

---

## Testing

Tests run against PostgreSQL only. Either have Docker running (a `postgres:16-alpine` container is started via testcontainers), or point to an existing database:

```bash
TEST_DATABASE_URL=postgresql+psycopg://localhost/on_time_test uv run pytest --cov
uv run ruff check . && uv run mypy .
```
