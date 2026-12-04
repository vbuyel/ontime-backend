# Аккаунт клиента: создание, изменение, удаление (ТЗ 4.2.2.2, 4.2.6.1, 4.1.5.4)

Backend part is done. This document describes the API for creating, viewing, updating, and deleting a **client account**
(`users` row without an organization).

All endpoints live under `/api`. Errors come back as `{"detail": "<Russian text>"}`, so the existing `api()` helper in
`src/api.ts` turns them into `ApiError(status, detail)`.

## Authentication & Role Separation

- Both owners and clients use the same `HttpOnly` session cookie `ot_session` (7 days).
- `GET /api/auth/me` now returns `phone: string | null` and `organization: Org | null`:
  - for a business owner: `organization` is an object (`Org`);
  - for a client account: `organization` is `null`.
- Client accounts cannot access owner endpoints (`/api/org`, `/api/services`, etc.) → **403** `{"detail": "Доступно только для владельца организации"}`.
- Business owners cannot access `/api/client/account` endpoints → **403** `{"detail": "Доступно только для аккаунта клиента"}`.
- Logout (`POST /api/auth/logout`), password reset (`POST /api/auth/reset-request`, `POST /api/auth/reset`), and
  email/password change with email confirmation (`POST /api/auth/change-request`, `POST /api/auth/change`) work for
  client accounts as well.

---

## Endpoints

### 1. `POST /api/auth/client/signup` — Create client account

Creates a client account and sets the `ot_session` cookie (logs the client in immediately).

**Request**

```json
{
  "email": "ivan@example.by",
  "password": "my-secret-password",
  "first_name": "Иван",
  "last_name": "Петров",
  "phone": "+375291234567"
}
```

| Field        | Type   | Rule                                                                                 |
|--------------|--------|--------------------------------------------------------------------------------------|
| `email`      | string | Required, valid email, unique (case-insensitive)                                     |
| `password`   | string | Required, 8–72 characters (max 72 UTF-8 bytes)                                       |
| `first_name` | string | Required, 1–100 characters after `strip()`                                           |
| `last_name`  | string | Required, 1–100 characters after `strip()`                                           |
| `phone`      | string | Required, format `^\+375[0-9]{9}$` (not unique — multiple accounts may share a phone)|

**201 Created**

```json
{
  "id": 42,
  "email": "ivan@example.by",
  "first_name": "Иван",
  "last_name": "Петров",
  "phone": "+375291234567",
  "created_at": "2026-12-04T15:00:00Z"
}
```

| Status | `detail`                                        | When                              |
|--------|-------------------------------------------------|-----------------------------------|
| 409    | `Пользователь с таким email уже зарегистрирован` | Email is already taken            |
| 422    | `Проверьте правильность заполнения полей`       | Validation failed                 |

---

### 2. `POST /api/auth/client/login` — Client login

Authenticates a client account and sets the `ot_session` cookie. Business owner credentials are rejected here.

**Request**

```json
{
  "email": "ivan@example.by",
  "password": "my-secret-password"
}
```

**204 No Content**

| Status | `detail`                                  | When                                                |
|--------|-------------------------------------------|-----------------------------------------------------|
| 401    | `Неверный email или пароль`               | Wrong credentials, deleted account, or owner account|
| 422    | `Проверьте правильность заполнения полей` | Invalid payload                                     |

---

### 3. `GET /api/client/account` — Get current client account

Requires an active client session (`ot_session` cookie).

**200 OK**

```json
{
  "id": 42,
  "email": "ivan@example.by",
  "first_name": "Иван",
  "last_name": "Петров",
  "phone": "+375291234567",
  "created_at": "2026-12-04T15:00:00Z"
}
```

| Status | `detail`                               | When                         |
|--------|----------------------------------------|------------------------------|
| 401    | `Требуется вход`                       | No session or deleted account|
| 403    | `Доступно только для аккаунта клиента` | Signed in as business owner  |

---

### 4. `PATCH /api/client/account` — Update client account profile

Partially updates the client's `first_name`, `last_name`, and/or `phone`. Only sent fields are updated; passing `null`
explicitly for any field is rejected with `422`.

To change `email` or `password`, use the existing confirmation flow: `POST /api/auth/change-request` →
`POST /api/auth/change`.

**Request** (all fields optional)

```json
{
  "first_name": "Пётр",
  "last_name": "Петров",
  "phone": "+375447654321"
}
```

| Field        | Type   | Rule                                       |
|--------------|--------|--------------------------------------------|
| `first_name` | string | Optional, 1–100 characters after `strip()` |
| `last_name`  | string | Optional, 1–100 characters after `strip()` |
| `phone`      | string | Optional, format `^\+375[0-9]{9}$`         |

**200 OK** — returns the updated `ClientAccount` object.

| Status | `detail`                                  | When                                   |
|--------|-------------------------------------------|----------------------------------------|
| 401    | `Требуется вход`                          | No session                             |
| 403    | `Доступно только для аккаунта клиента`    | Signed in as business owner            |
| 422    | `Проверьте правильность заполнения полей` | Invalid value or explicit `null` field |

---

### 5. `DELETE /api/client/account` — Delete client account and personal data

Deletes (anonymizes) the client account and all linked CRM profiles (`clients.user_id`), removes matching callback
requests, frees the original email for future registration, invalidates the session, and clears the `ot_session` cookie.

**Request**: no body.

**204 No Content**

| Status | `detail`                               | When                        |
|--------|----------------------------------------|-----------------------------|
| 401    | `Требуется вход`                       | No session                  |
| 403    | `Доступно только для аккаунта клиента` | Signed in as business owner |

---

## TypeScript types & `api()` usage

```ts
export type ClientAccount = {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
  phone: string | null;
  created_at: string;
};

export type ClientSignupPayload = {
  email: string;
  password: string;
  first_name: string;
  last_name: string;
  phone: string;
};

export type ClientAccountPatch = Partial<Pick<ClientAccount, "first_name" | "last_name"> & { phone: string }>;

// Update existing Me type in src/api.ts:
export type Me = {
  email: string;
  first_name: string;
  last_name: string;
  phone: string | null;
  organization: Org | null;
};

// Create account (also starts session)
const created = await api<ClientAccount>("/auth/client/signup", payload);

// Login as client
await api("/auth/client/login", { email, password });

// Fetch account
const account = await api<ClientAccount>("/client/account");

// Update profile
const updated = await api<ClientAccount>("/client/account", { first_name: "Пётр", phone: "+375447654321" }, "PATCH");

// Delete account (ask user for confirmation in UI first, then redirect to / or /login)
await api("/client/account", undefined, "DELETE");
```
