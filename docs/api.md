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
    participant API as Market View Backend (/api/v1)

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
- **`POST /api/v1/organizations`** — Create Organization
  - **Request Body**:
    ```json
    {
      "name": "Downtown Wellness Clinic",
      "timezone": "America/New_York"
    }
    ```
  - **Response (201)**:
    ```json
    {
      "id": "3234dcb7-2fbf-4460-9169-b58a564f8f4a",
      "name": "Downtown Wellness Clinic",
      "timezone": "America/New_York"
    }
    ```

- **`GET /api/v1/organizations`** — List Organizations (Paginated)
  - **Query Params**: `limit=50`, `cursor={token}`
  - **Response (200)**: `Page[Organization]`

- **`GET /api/v1/organizations/{organization_id}`** — Get Organization by ID
  - **Response (200)**: `Organization`
  - **Error (404)**: If organization is not found.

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
- **`POST /api/v1/customers`** — Register Customer Profile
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
  - **Error (409)**: If `phone` is already registered.

- **`GET /api/v1/customers`** — List Customers (Paginated)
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
    - `completed`: Transition from `confirmed`
  - **Response (200)**: Updated `Booking` object
  - **Error (409)**: If the state transition is illegal (e.g. attempting to cancel an already completed booking).

- **`POST /api/v1/bookings/{booking_id}/reschedule`** — Reschedule Booking
  - **Query Param / JSON**: `start=2026-10-01T14:00:00Z`
  - **Response (200)**: Updated `Booking` object with new start/end times.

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

### 4.1 Register User
- **`POST /api/v1/auth/register`** (Status `201 Created`)
  - **Request Body**:
    ```json
    {
      "email": "user@example.com",
      "password": "SecurePassword123!",
      "organization_id": "3234dcb7-2fbf-4460-9169-b58a564f8f4a",
      "role": "staff"
    }
    ```
  - **Response (201)**:
    ```json
    {
      "id": "7b9b9c10-3473-4b13-a554-d015270a2892",
      "email": "user@example.com",
      "organization_id": "3234dcb7-2fbf-4460-9169-b58a564f8f4a",
      "role": "staff",
      "is_active": true,
      "created_at": "2026-09-25T16:00:00Z"
    }
    ```
  - *Note*: Passwords are encrypted using `bcrypt` and compared securely on login. A welcome email is dispatched to the user.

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
  - **Response (200)**: `TokenPair` (new access & refresh tokens; old tokens revoked).

### 4.4 Current User Profile
- **`GET /api/v1/auth/me`** (Status `200 OK`)
  - **Headers**: `Authorization: Bearer <access_token>`
  - **Response (200)**: `UserResponse`

### 4.5 Forgot & Reset Password Flow
- **`POST /api/v1/auth/forgot-password`** (Status `202 Accepted`)
  - **Request Body**: `{"email": "user@example.com"}`
  - Dispatches password reset link with cryptographically signed token via email.
- **`POST /api/v1/auth/reset-password`** (Status `200 OK`)
  - **Request Body**: `{"token": "...", "new_password": "NewSecurePassword456!"}`

