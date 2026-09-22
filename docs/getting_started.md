# Getting Started — Market View Backend

Welcome to the **Market View Backend** project! This guide walks you through setting up your local development environment, running database migrations, executing verification suites, and starting the API server.

---

## 1. Prerequisites

Before starting, ensure you have the following installed on your system:
- **Python 3.13+**
- **PostgreSQL 16+** (with `btree_gist` extension support)
- **Homebrew** (macOS) or package manager of choice

---

## 2. Environment Setup

### 2.1 Clone and Virtual Environment

Create and activate a dedicated virtual environment:

```bash
cd market-view-backend
python3 -m venv .venv
source .venv/bin/activate
```

### 2.2 Install Dependencies

Install all runtime, development, and testing dependencies:

```bash
pip install -e ".[dev]"
```

Or install using standard pip:

```bash
pip install fastapi "uvicorn[standard]" "sqlalchemy>=2.0.36" "psycopg[binary]" alembic python-dotenv "structlog>=24.4.0" pydantic httpx
```

---

## 3. Database Configuration

### 3.1 Start PostgreSQL

Ensure PostgreSQL is running locally:

```bash
# macOS with Homebrew:
brew services start postgresql@18

# Verify connectivity:
pg_isready
```

### 3.2 Create the Database

Create the development database `market_view`:

```bash
createdb market_view
```

### 3.3 Configure Environment Variables

Create a `.env` file in the project root:

```env
# Database connection string using psycopg3 driver
DATABASE_URL=postgresql+psycopg://localhost/market_view

# Environment mode: development or production
APP_ENV=development

# Allowed CORS origins (comma-separated or * for development)
CORS_ORIGINS=*
```

---

## 4. Running Database Migrations

The database schema is managed through **Alembic**.

### Apply Migrations to Head:

```bash
alembic upgrade head
```

### Check Current Migration Version:

```bash
alembic current
```

### Create a New Migration (after modifying ORM models):

```bash
alembic revision --autogenerate -m "describe changes here"
```

---

## 5. Verification & Testing

The backend includes a comprehensive 8-point integration suite that verifies database connectivity, CRUD operations, composite foreign keys, transactional outbox guarantees, and PostgreSQL `EXCLUDE USING gist` double-booking guards.

Run the verification suite:

```bash
python -m database.verify
```

Expected Output:
```text
============================================================
  Market View — PostgreSQL Verification Suite
============================================================

  ✅ PASS  1. DB connectivity — connected to market_view
  ✅ PASS  2. Organization CRUD — org_id=...
  ✅ PASS  3. Service (catalog) CRUD — svc_id=...
  ✅ PASS  4. Personnel + working hours — pers_id=..., eligible for service
  ✅ PASS  5. Customer creation — cust_id=...
  ✅ PASS  6. Booking creation (ACID) — booking_id=..., outbox event verified
  ✅ PASS  7. Double-booking prevention — EXCLUDE constraint raised SlotConflictError as expected
  ✅ PASS  8. State machine + audit — held→confirmed→completed, invalid transition blocked, 2 audit entries

============================================================
  Result: 8/8 checks passed
============================================================
```

---

## 6. Running the API Server

Start the development server with auto-reload:

```bash
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Once running:
- **Interactive Swagger UI**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- **OpenAPI Schema**: [http://127.0.0.1:8000/openapi.json](http://127.0.0.1:8000/openapi.json)
- **Health Check**: [http://127.0.0.1:8000/api/v1/health](http://127.0.0.1:8000/api/v1/health)

---

## 7. API Usage & Keyset Pagination

All listing endpoints support cursor-based (keyset) pagination for high performance and stability:

### Query Parameters:
- `organization_id` *(optional/recommended)*: UUID of tenant organization for data isolation.
- `limit` *(optional, default 50, max 200)*: Maximum number of records per page.
- `cursor` *(optional)*: Opaque base64 token returned as `next_cursor` from the previous page request.

### Example Request:

```bash
curl -X GET "http://127.0.0.1:8000/api/v1/bookings?organization_id=3234dcb7-2fbf-4460-9169-b58a564f8f4a&limit=2"
```

### Example Response:

```json
{
  "items": [
    {
      "id": "7b9b9c10-3473-4b13-a554-d015270a2892",
      "organization_id": "3234dcb7-2fbf-4460-9169-b58a564f8f4a",
      "customer_id": "946d61be-04cc-4822-a293-37d8be15dd88",
      "service_id": "1578b0e4-3789-4945-8dab-fc1b1fe120f3",
      "personnel_id": "0f58a39d-b9c6-4027-a919-6415d8e4191d",
      "start": "2026-10-01T09:00:00Z",
      "end": "2026-10-01T10:00:00Z",
      "status": "held"
    }
  ],
  "next_cursor": "MjAyNi0wOS0yMlQxMjo0NjoyMC4wMDBafDdiOWI5YzEwLTM0NzMtNGIxMy1hNTU0LWQwMTUyNzBhMjg5Mg==",
  "limit": 2
}
```

To fetch the next page, pass the token as the `cursor` query parameter:

```bash
curl -X GET "http://127.0.0.1:8000/api/v1/bookings?organization_id=3234dcb7-2fbf-4460-9169-b58a564f8f4a&cursor=MjAyNi0wOS0yMlQxMjo0NjoyMC4wMDBafDdiOWI5YzEwLTM0NzMtNGIxMy1hNTU0LWQwMTUyNzBhMjg5Mg==&limit=2"
```
