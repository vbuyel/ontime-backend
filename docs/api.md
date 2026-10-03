# API Specification & Frontend Integration Guide

> **Audience**: Frontend Engineers & API Consumers  
> **API Version**: `v1`  
> **Base URL**: `http://localhost:8000/api/v1` (or relative `/api/v1`)  
> **Interactive Documentation**: `http://localhost:8000/docs` (Swagger UI)

---

## 1. Minimal Schema of Dependencies & User Booking Flow

This diagram illustrates the lifecycle of selecting, querying availability, booking, and confirming an appointment from a frontend client.

```mermaid
sequenceDiagram
    autonumber
    actor User as Client / User
    participant App as Frontend Web/Mobile
    participant API as On Time Backend (/api/v1)

    User->>App: 1. Selects Organization
    App->>API: GET /organizations
    API-->>App: Page[Organization]

    User->>App: 2. Selects Desired Service
    App->>API: GET /services?organization_id={org_id}
    API-->>App: Page[OfferedService]

    User->>App: 3. Picks Date (e.g. 2026-10-01)
    App->>API: GET /availability?service_id={svc_id}&day=2026-10-01
    API-->>App: list[Slot] (personnel_id, start, end)

    User->>App: 4. Clicks "Book Appointment"
    App->>API: POST /bookings (customer_id, service_id, personnel_id, start)
    alt Slot is Open
        API-->>App: 201 Created (Booking in "held" status)
        App-->>User: Show Payment / Confirmation Screen
    else Slot Taken / Concurrent Conflict
        API-->>App: 409 Conflict {"detail": "Time slot is no longer available"}
        App-->>User: Display slot conflict message & refresh slots
    end

    User->>App: 5. Confirms / Completes Booking
    App->>API: POST /bookings/{id}/status/confirmed
    API-->>App: 200 OK (Booking in "confirmed" status)
```

---

## 2. Core API Conventions & Design Structure

### 2.1 Standard Keyset (Cursor-Based) Pagination
All collection list endpoints return a standardized `Page[T]` envelope instead of unbounded arrays:

```json
{
  "items": [ ... ],
  "next_cursor": "MjAyNi0wOS0yMlQxMjo0NjoyMC4wMDBafDgyYjNmMDc4...",
  "limit": 50
}
```

- **Query Parameters**:
  - `limit`: *(Optional, default 50, max 200)* Number of records to return.
  - `cursor`: *(Optional)* Pass the `next_cursor` string from the previous response to retrieve the next page.
  - `organization_id`: *(Required/Recommended)* Scopes the query to a specific tenant organization.
- **End of Results**: When `next_cursor` is `null`, there are no further records.

### 2.2 Error Handling & Status Codes
All error responses adhere to the standard JSON error structure:

```json
{
  "detail": "Descriptive error message"
}
```

| HTTP Status | Meaning | Common Scenarios |
| :--- | :--- | :--- |
| **`200 OK`** | Success | Entity retrieved, state updated, list fetched |
| **`201 Created`** | Created | Resource successfully created (`POST`) |
| **`400 Bad Request`** | Bad Request | Malformed parameter or unparseable query |
| **`404 Not Found`** | Not Found | Entity UUID not found in database |
| **`409 Conflict`** | Conflict | **Slot conflict** (already booked) or **invalid state machine transition** |
| **`422 Unprocessable`**| Validation Error | Missing required fields, schema mismatch, or missing timezone |

### 2.3 Distributed Tracing (`X-Request-ID`)
Every HTTP response includes an `X-Request-ID` header. If your client sends an `X-Request-ID` in the request header, the backend preserves and correlates it across all service logs:

```http
X-Request-ID: 7b9b9c10-3473-4b13-a554-d015270a2892
```

---

## 3. API Endpoints Reference

### 3.1 Health Check
- **`GET /api/v1/health`**
  - **Response (200)**:
    ```json
    {
      "status": "ok",
      "timestamp": "2026-09-22T12:46:16.331808Z"
    }
    ```

---

### 3.2 Organizations
- **`POST /api/v1/organizations`** — *removed.* Organizations are created only by `POST /api/v1/auth/register/business` (organization + first admin in one transaction).

- **`GET /api/v1/organizations`** — The caller's own organization (`admin`/`staff` only; returns a one-item page).

- **`GET /api/v1/organizations/{organization_id}`** — Get Organization by ID (public storefront data)
  - **Response (200)**: `Organization`
  - **Error (404)**: If organization is not found.

- **`POST /api/v1/organizations/{organization_id}/invitations`** (`admin` of that organization, `201`)
  - **Request Body**: `{"email": "master@example.com", "personnel_id": "..."}`
  - Sends an e-mail with a single-use link (`{FRONTEND_URL}/accept-invitation?token=...`, valid `INVITATION_EXPIRE_HOURS`, default 72). The master must already exist as `personnel` of the same organization.
  - **Errors**: `404` other organization / unknown master, `409` e-mail already registered.

---

### 3.3 Services (Catalog)
- **`POST /api/v1/services`** — Create Catalog Service
  - **Request Body**:
    ```json
    {
      "organization_id": "3234dcb7-2fbf-4460-9169-b58a564f8f4a",
      "name": "60-Min Physical Therapy",
      "duration_minutes": 60,
      "cost": 120.00,
      "currency": "USD"
    }
    ```
  - **Response (201)**:
    ```json
    {
      "id": "1578b0e4-3789-4945-8dab-fc1b1fe120f3",
      "organization_id": "3234dcb7-2fbf-4460-9169-b58a564f8f4a",
      "name": "60-Min Physical Therapy",
      "duration_minutes": 60,
      "cost": 120.00,
      "currency": "USD",
      "version": 1,
      "active": true
    }
    ```

- **`GET /api/v1/services`** — List Services
  - **Query Params**: `organization_id={org_id}`, `limit=50`, `cursor={token}`
  - **Response (200)**: `Page[OfferedService]`

- **`GET /api/v1/services/{service_id}`** — Get Service by ID
  - **Response (200)**: `OfferedService`
  - **Error (404)**: If service is not found.

---

### 3.4 Personnel
- **`POST /api/v1/personnel`** — Register Personnel / Staff
  - **Request Body**:
    ```json
    {
      "organization_id": "3234dcb7-2fbf-4460-9169-b58a564f8f4a",
      "name": "Dr. Sarah Jenkins",
      "service_ids": ["1578b0e4-3789-4945-8dab-fc1b1fe120f3"],
      "work_start": "09:00:00",
      "work_end": "17:00:00"
    }
    ```
  - **Response (201)**: `Personnel` object

- **`GET /api/v1/personnel`** — List Personnel
  - **Query Params**: `organization_id={org_id}`, `limit=50`, `cursor={token}`
  - **Response (200)**: `Page[Personnel]`

- **`GET /api/v1/personnel/{personnel_id}`** — Get Personnel by ID
  - **Response (200)**: `Personnel`
  - **Error (404)**: If personnel is not found.

---

### 3.5 Customers
- **`POST /api/v1/customers`** — Add a client to your organization's client base (`admin`/`staff`)
  - **Request Body**:
    ```json
    {
      "first_name": "Jane",
      "last_name": "Doe",
      "phone": "+12125550199",
      "email": "jane.doe@example.com"
    }
    ```
  - **Response (201)**: `Customer` object
  - Phone is normalised to E.164. If a global profile with this number already exists it is reused and linked to your organization.
  - **Error (409)**: The number is already in your organization's client base.

- **`GET /api/v1/customers`** — List your organization's clients (Paginated; never other organizations')
  - **Query Params**: `limit=50`, `cursor={token}`
  - **Response (200)**: `Page[Customer]`

- **`GET /api/v1/customers/{customer_id}`** — Get Customer by ID
  - **Response (200)**: `Customer`
  - **Error (404)**: If customer is not found.

---

### 3.6 Availability (Slots Engine)
- **`GET /api/v1/availability`** — Query Open Appointment Slots
  - **Query Params**:
    - `service_id`: UUID of the catalog service *(Required)*
    - `day`: Target date in `YYYY-MM-DD` format *(Required)*
  - **Response (200)**:
    ```json
    [
      {
        "personnel_id": "0f58a39d-b9c6-4027-a919-6415d8e4191d",
        "start": "2026-10-01T09:00:00Z",
        "end": "2026-10-01T10:00:00Z"
      },
      {
        "personnel_id": "0f58a39d-b9c6-4027-a919-6415d8e4191d",
        "start": "2026-10-01T09:30:00Z",
        "end": "2026-10-01T10:30:00Z"
      }
    ]
    ```

---

### 3.7 Bookings (Lifecycle Management)
- **`POST /api/v1/bookings`** — Create Appointment (Initial `held` status)
  - **Request Body**:
    ```json
    {
      "customer_id": "946d61be-04cc-4822-a293-37d8be15dd88",
      "service_id": "1578b0e4-3789-4945-8dab-fc1b1fe120f3",
      "personnel_id": "0f58a39d-b9c6-4027-a919-6415d8e4191d",
      "start": "2026-10-01T09:00:00Z"
    }
    ```
  - **Response (201)**:
    ```json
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
    ```
  - **Conflict Response (409)**:
    ```json
    {
      "detail": "Time slot is no longer available"
    }
    ```

- **`GET /api/v1/bookings`** — List Bookings
  - **Query Params**: `organization_id={org_id}`, `limit=50`, `cursor={token}`
  - **Response (200)**: `Page[Booking]`

- **`GET /api/v1/bookings/{booking_id}`** — Get Booking by ID
  - **Response (200)**: `Booking`
  - **Error (404)**: If booking is not found.

- **`POST /api/v1/bookings/{booking_id}/status/{status}`** — State Machine Transition
  - **Allowed Statuses**:
    - `confirmed`: Transition from `held`
    - `cancelled`: Transition from `held` or `confirmed`
    - `completed`: Transition from `confirmed`, only once the appointment has started
    - `no_show`: Transition from `confirmed`, only once the appointment has started
    - (`held` and `expired` are never a manual target → 422)
  - **Response (200)**: Updated `Booking` object
  - **Error (409)**: If the state transition is illegal (e.g. attempting to cancel an already completed booking), the visit has not started yet, or a `held` booking's hold (`held_until`) has expired (it becomes `expired`).

- **`POST /api/v1/bookings/{booking_id}/cancel`** — Cancel Booking (customer / admin)
  - **Body (optional)**: `{ "reason": "..." }`
  - **Response (200)**: `Booking` with `status=cancelled`, `cancelled_at`, `cancelled_by` (`customer` | `business` | `system`), `cancellation_reason`.
  - `DELETE /api/v1/bookings/{booking_id}` is an alias (204); bookings are never physically deleted.

- **`POST /api/v1/bookings/{booking_id}/reschedule`** — Reschedule Booking
  - **Query Param / JSON**: `start=2026-10-01T14:00:00Z`
  - **Response (200)**: Updated `Booking` object with new start/end times.
  - Same validation as creation: past start → 422, inactive service → 422, outside working hours / day off / occupied → 409.

- **Booking creation** (`POST /api/v1/bookings`): a new booking is `held` and carries `held_until` (default TTL 15 min, `BOOKING_HOLD_TTL_MINUTES`). A `held` booking past `held_until` no longer blocks the slot.

- **Availability** (`GET /api/v1/availability?service_id=&day=`): `day` is a date in the organization's timezone; slots carry the organization's UTC offset, follow `slot_step_minutes`, skip the past and `min_lead_minutes`, and respect working hours and schedule exceptions.

- **Organization settings**: `PATCH /api/v1/organizations/{id}/settings` (admin) — `slot_step_minutes` ∈ {5,10,15,20,30,60}, `min_lead_minutes` ≥ 0.

- **Resource management** (admin unless noted; a resource of another organization is always `404`):
  - **PATCH** sends only the fields to change (`null` is accepted only for `customer.email`; an empty body or an unknown field → `422`):
    `PATCH /organizations/me` (name, timezone, slot_step_minutes, min_lead_minutes) · `PATCH /services/{id}` (name, duration_minutes, cost, active) · `PATCH /personnel/{id}` (name, bio) · `PATCH /customers/{id}` (first_name, last_name, phone, email; admin/staff).
  - A new `cost` / `duration_minutes` bumps the service `version`. A new duration also applies to the **future live bookings** of that service (end time moves, price snapshot stays); `409` if it would overlap the master's next booking.
  - A client profile is global: `PATCH /customers/{id}` is `409` when the client has their own account or is also a client of another business.
  - `PUT /personnel/{id}/services` (`{"service_ids": [...]}`, full replacement) and `DELETE /personnel/{id}/services/{service_id}`: `409` when a removed service still has live future bookings with the master, `422` for a service outside the organization.
  - **DELETE** is a soft delete (`deleted_at`): `DELETE /services/{id}` (existing bookings and history stay, no new bookings) · `DELETE /personnel/{id}` (`409` listing the bookings while live future ones exist; the staff account is disabled) · `DELETE /customers/{id}` (`409` with active bookings; removes the client from the business, and erases the profile when nobody else uses it, freeing the phone) · `DELETE /organizations/{id}` (archives it: live bookings cancelled with `organization_deleted`, accounts disabled, orphaned client data erased, payments kept; emits `organization.deleted`).
  - **Account** — `PATCH /auth/me` `{"current_password", "email"?, "new_password"?}`: a new password revokes every session; a new e-mail is mailed a link to the *new* address and applied by `POST /auth/me/email/confirm` `{"token"}` (`409` if taken). `DELETE /auth/me`: customer → GDPR erasure (live bookings cancelled, profile anonymised), staff → account disabled, last admin → `409`.
- **Search & filters** (`GET`, all combinable with `limit` / `cursor`):
  - `/bookings` — `status` (repeat for several), `personnel_id`, `customer_id`, `from` (inclusive) / `to` (exclusive) on the start time, both with a timezone. **Sorted by start time**; the cursor follows that order. A customer / master can only narrow their own scope.
  - `/customers` — `phone` (exact, any format, normalised to E.164) and `q` (every word must match the first name, last name or e-mail, case-insensitive).
  - `/services` — `active` and `q` (substring of the name).
- **Analytics** (admin; "today" / "month" are in the organization's timezone):
  - `GET /analytics/dashboard` — `today_bookings`, `monthly_revenue` (completed visits), `new_customers` (this month), `occupancy_rate` (today: booked / working time, 0–1).
  - `GET /analytics/revenue?month=YYYY-MM` — total plus `breakdown_by_service` and `breakdown_by_day` of completed visits (price snapshots). Reports are single-currency: the dominant one.
  - `GET /analytics/bookings?from_date=&to_date=` — counts per status incl. `no_show` and `expired` (default: current month; max 366 days).
- **Reviews**:
  - `POST /bookings/{id}/review` (customer, own booking) `{"rating": 1-5, "comment"?}` → `201`; `404` for somebody else's booking, `422` unless the visit is `completed` and ended at most 2 days ago, `409` for a second review. Reviews cannot be edited.
  - `GET /personnel/{id}/reviews` (public) — published reviews, newest first, author = first name only. `Personnel` carries `rating_avg` / `rating_count`.
  - `POST /reviews/{id}/hide` (admin) — moderation; the rating is recalculated.

- **Personnel schedule** (admin; `GET` also staff):
  - `GET|PUT /api/v1/personnel/{id}/working-hours` — `PUT` replaces the whole weekly schedule (`{"hours": [{weekday, work_start, work_end}]}`); `DELETE .../working-hours/{entry_id}`.
  - `GET|POST /api/v1/personnel/{id}/schedule-exceptions`, `DELETE .../{exception_id}` — day off (`unavailable: true`) or alternate hours for one date; 409 if active bookings would fall outside the new schedule.

---

### 3.8 Notifications
- **`GET /api/v1/notifications`** — List Notifications
  - **Query Params**: `organization_id={org_id}`, `limit=50`, `cursor={token}`
  - **Response (200)**: `Page[Notification]`
  - *Note*: Triggered automatically by domain events on appointment status transitions.

---

### 3.9 Integrations (Calendar Sync)
- **`GET /api/v1/integrations/calendar-events`** — List Calendar Events
  - **Query Params**: `organization_id={org_id}`, `limit=50`, `cursor={token}`
  - **Response (200)**: `Page[CalendarEvent]`

---

### 3.10 Audit Trail
- **`GET /api/v1/audit`** — List Audit Log Entries
  - **Query Params**: `organization_id={org_id}`, `limit=50`, `cursor={token}`
  - **Response (200)**: `Page[AuditEntry]`

---

## 4. Authentication Endpoints (`/api/v1/auth`)

### 4.1 Registration & Onboarding
There is no open `register` endpoint: `role` and `organization_id` can never be chosen by the caller.

- **`POST /api/v1/auth/register/business`** (`201`) — creates the organization **and** its `admin` user in one transaction.
  ```json
  {"organization_name": "Downtown Clinic", "timezone": "America/New_York", "email": "owner@example.com", "password": "correct horse battery"}
  ```
- **`POST /api/v1/auth/register/customer`** (`201`) — marketplace customer (global profile + `customer` user, `organization_id = null`).
  ```json
  {"first_name": "Ann", "last_name": "Lee", "phone": "+380501234567", "email": "ann@example.com", "password": "correct horse battery"}
  ```
  A phone that already has a profile → `409` (phone ownership is not verified in the MVP).
- **`POST /api/v1/auth/accept-invitation`** (`201`) — `{"token": "...", "password": "..."}`; creates the `staff` user bound to the invited master. Invalid / expired / used token → `422`.

**Response (201)** (`UserResponse`):
```json
{
  "id": "7b9b9c10-3473-4b13-a554-d015270a2892",
  "email": "owner@example.com",
  "organization_id": "3234dcb7-2fbf-4460-9169-b58a564f8f4a",
  "role": "admin",
  "customer_id": null,
  "personnel_id": null,
  "is_active": true,
  "created_at": "2026-09-25T16:00:00Z"
}
```
- **Passwords**: 10–72 **bytes** (UTF-8), no composition rules, common/sequential passwords rejected (`422`).
- **E-mail** is case-insensitive (stored lower-case); phones are normalised to E.164 (`+380 50 123 45 67` and `380501234567` are the same number).

### 4.2 Login
- **`POST /api/v1/auth/login`** (Status `200 OK`)
  - **Request Body**:
    ```json
    {
      "email": "user@example.com",
      "password": "SecurePassword123!"
    }
    ```
  - **Response (200)**:
    ```json
    {
      "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ...",
      "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ...",
      "token_type": "bearer"
    }
    ```

### 4.3 Refresh Tokens
- **`POST /api/v1/auth/refresh`** (Status `200 OK`)
  - **Request Body**: `{"refresh_token": "..."}`
  - **Response (200)**: `TokenPair`. Only the **used** refresh token is revoked (rotation) — other devices stay signed in.
  - Presenting an already-used refresh token is treated as theft: **all** sessions of the user are revoked. An access token is not accepted here, and vice versa.
  - Invalid/expired/revoked tokens → `401` with `WWW-Authenticate: Bearer`.

### 4.3.1 Logout
- **`DELETE /api/v1/auth/sessions/current`** (`204`) — body `{"refresh_token": "..."}`; revokes that token (idempotent).
- **`POST /api/v1/auth/sessions/revoke-all`** (`204`, Bearer) — logout everywhere.

### 4.4 Current User Profile
- **`GET /api/v1/auth/me`** (Status `200 OK`)
  - **Headers**: `Authorization: Bearer <access_token>`
  - **Response (200)**: `UserResponse`

### 4.4.1 Update / Delete Account
- **`PATCH /api/v1/auth/me`** — body `{"current_password": "...", "email": "new@example.com", "new_password": "..."}` (at least one of `email` / `new_password`). Wrong current password → `422`.
- **`POST /api/v1/auth/me/email/confirm`** — body `{"token": "..."}` from the link mailed to the new address; switches the sign-in e-mail and revokes all sessions.
- **`DELETE /api/v1/auth/me`** (`204`) — closes the account (see *Resource management*).

### 4.5 Forgot & Reset Password Flow
- **`POST /api/v1/auth/forgot-password`** (Status `202 Accepted`)
  - **Request Body**: `{"email": "user@example.com"}`
  - Dispatches password reset link with cryptographically signed token via email.
- **`POST /api/v1/auth/reset-password`** (Status `200 OK`)
  - **Request Body**: `{"token": "...", "new_password": "NewSecurePassword456!"}`

---

## 5. Access Control (RBAC) & Tenant Scope

Roles: `admin` (organization owner), `staff` (a master of the organization), `customer` (marketplace client, no organization). Missing/invalid token → `401`; wrong role → `403`.

**Tenant scope.** For `admin`/`staff` the organization always comes from the token — never from a query parameter or body. Anything that belongs to another organization is answered with **`404`** (not `403`), so its existence is not revealed. (`organization_id` in `POST /services` / `POST /personnel` bodies must equal your own organization, otherwise `404`. On the public `GET /services` and `GET /personnel` the `organization_id` query selects a storefront for anonymous callers and is ignored for signed-in `admin`/`staff`.)

| Resource | Public | customer | staff | admin |
| --- | --- | --- | --- | --- |
| `GET /services`, `GET /personnel`, `GET /availability`, `GET /organizations/{id}`, `/health` | ✅ | ✅ | ✅ | ✅ |
| `POST /bookings` | — | own (`customer_id` = self) | for clients of own org | for clients of own org |
| `GET /bookings`, `GET /bookings/{id}` | — | only own | own (as master) | whole organization |
| Status transitions | — | `cancelled` of own | `completed` of own | all |
| `POST /bookings/{id}/reschedule` | — | own | — | ✅ |
| CRUD services / personnel, invitations | — | — | — | ✅ |
| `GET/POST /customers`, `GET /customers/{id}` | — | — | own org clients | own org clients |
| analytics, billing, audit, notifications, integrations | — | — | — | ✅ |
| `GET /organizations` (own organization) | — | — | ✅ | ✅ |

A customer who books at a business is added to that business's client base automatically. `POST /billing/system/process-overdue` no longer exists (it becomes a background job).

## 6. Rate Limits

Exceeding a limit returns `429` with a `Retry-After` header.

| Scope | Limit |
| --- | --- |
| every endpoint (per IP) | `RATE_LIMIT_DEFAULT` (100/minute) |
| `POST /auth/login` | 5/minute per IP **and** 10/hour per e-mail |
| `POST /auth/forgot-password` | 3/minute per IP |
| `POST /auth/register/*`, `POST /auth/accept-invitation` | 10/minute per IP |

Counters are in-memory per process by default: run a single worker or set `RATE_LIMIT_STORAGE_URI` to Redis. Behind a reverse proxy run uvicorn with `--proxy-headers` and `FORWARDED_ALLOW_IPS=<proxy ip>` so the real client IP is used.
