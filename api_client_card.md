# API for the frontend — Карточка клиента

Backend endpoints for CRM clients and the «Карточка клиента» page (`/app/clients` and `/app/clients/:id`).
All errors come back as `{"detail": "<Russian text>"}`, so the existing `api()` helper turns them into
`ApiError(status, detail)`. Show `error.message` as is.

All `/api/clients*` endpoints require the owner session cookie (`ot_session`).

---

## 1. Список клиентов (с фильтрами и статистикой)

`GET /api/clients`. Requires the session cookie.

Query parameters (all optional):

| Param           | Type   | Default | Notes                                                                                     |
|-----------------|--------|---------|-------------------------------------------------------------------------------------------|
| `q`             | string | —       | Search by `name` (case-insensitive substring) or `phone` (prefix, e.g. `+37529`)          |
| `tag`           | string | —       | Filter by tag (case-insensitive, trimmed)                                                 |
| `has_consent`   | bool   | —       | `true`: active marketing consent (`marketing_consent_at` set and not unsubscribed); `false`: no consent or unsubscribed |
| `inactive_days` | int    | —       | `1..3650`. Clients with no completed visits (`done`) in the last N days (including 0 visits) |
| `limit`         | int    | `100`   | `1..500`. Max rows returned                                                               |
| `offset`        | int    | `0`     | `>= 0`. Pagination offset                                                                 |

Returns active (non-deleted) clients sorted by `last_visit_at DESC NULLS LAST`, then `created_at DESC`.
Backward-compatible with the existing `Clients.tsx` table (returns a JSON array).

**200**

```json
[
  {
    "id": 12,
    "name": "Анна Иванова",
    "phone": "+375291112233",
    "email": "anna@example.by",
    "telegram_connected": true,
    "marketing_consent_at": "2030-05-20T09:00:00Z",
    "unsubscribed_at": null,
    "blocked_at": null,
    "deleted_at": null,
    "tags": ["vip", "постоянный"],
    "visits_count": 3,
    "revenue": "135.00",
    "last_visit_at": "2030-05-28T13:00:00Z",
    "created_at": "2030-01-10T10:15:00Z"
  }
]
```

| Field                  | Type              | UI meaning                                                                                     |
|------------------------|-------------------|------------------------------------------------------------------------------------------------|
| `id`                   | int               | Client id (`/app/clients/:id`)                                                                 |
| `name`                 | string            | Client name                                                                                    |
| `phone`                | string \| null    | `+375XXXXXXXXX` (`null` only after deletion)                                                   |
| `email`                | string \| null    | Email, if provided                                                                             |
| `telegram_connected`   | bool              | Show «Подключён» / «Нет»                                                                       |
| `marketing_consent_at` | ISO datetime \| null | Date of marketing consent (show in `Europe/Minsk`)                                          |
| `unsubscribed_at`      | ISO datetime \| null | Date client unsubscribed from broadcasts                                                    |
| `blocked_at`           | ISO datetime \| null | Non-null when blocked (show badge «Заблокирован»)                                           |
| `deleted_at`           | ISO datetime \| null | Always `null` in `GET /api/clients`                                                         |
| `tags`                 | string[]          | Lowercase tags, sorted alphabetically                                                          |
| `visits_count`         | int               | Number of completed (`done`) visits (`confirmed_at` set and `ends_at <= now`)                  |
| `revenue`              | decimal string    | Estimated revenue across `done` visits (format as `45 BYN` / `1,5 BYN`)                        |
| `last_visit_at`        | ISO datetime \| null | `ends_at` of the latest `done` visit, or `null` if none yet                                 |
| `created_at`           | ISO datetime      | First seen date                                                                                |

| Status | `detail`                                  | When                                              |
|--------|-------------------------------------------|---------------------------------------------------|
| 401    | «Требуется вход»                          | No session                                        |
| 422    | «Проверьте правильность заполнения полей» | Invalid query param (`inactive_days`, `limit`, `offset`, `has_consent`) |

---

## 2. Карточка клиента

`GET /api/clients/{client_id}`. Requires the session cookie.

Returns the full client profile, notes, tags, computed stats and visit history (`records`, newest first).
Deleted clients remain readable by direct link in anonymized form (`name: "Удалённый клиент"`, `phone: null`, `deleted_at` set) so links from historical records do not break.

**200**

```json
{
  "id": 12,
  "name": "Анна Иванова",
  "phone": "+375291112233",
  "email": "anna@example.by",
  "telegram_connected": true,
  "marketing_consent_at": "2030-05-20T09:00:00Z",
  "unsubscribed_at": null,
  "blocked_at": null,
  "deleted_at": null,
  "tags": ["vip"],
  "visits_count": 1,
  "revenue": "45.00",
  "last_visit_at": "2030-05-28T13:00:00Z",
  "created_at": "2030-01-10T10:15:00Z",
  "notes": "Предпочитает утренние слоты, любит капучино",
  "records": [
    {
      "id": 42,
      "starts_at": "2030-06-05T09:00:00Z",
      "ends_at": "2030-06-05T10:00:00Z",
      "service_id": 1,
      "service": "Стрижка",
      "staff_id": 2,
      "staff": "Оксана",
      "price": "45.00",
      "status": "pending",
      "confirmed_at": null,
      "confirm_by": "2030-06-04T20:00:00Z"
    },
    {
      "id": 31,
      "starts_at": "2030-05-28T12:00:00Z",
      "ends_at": "2030-05-28T13:00:00Z",
      "service_id": 1,
      "service": "Стрижка",
      "staff_id": 2,
      "staff": "Оксана",
      "price": "45.00",
      "status": "done",
      "confirmed_at": "2030-05-27T10:00:00Z",
      "confirm_by": null
    }
  ]
}
```

`records[]`:

| Field          | Type                              | Meaning                                                                |
|----------------|-----------------------------------|------------------------------------------------------------------------|
| `id`           | int                               | Record id (can be passed to `/records/{id}/confirm` or `/decline` when `pending`) |
| `starts_at`, `ends_at` | ISO datetime (UTC)        | Visit interval (render in `Europe/Minsk`)                              |
| `service_id`, `service` | int, string              | Service id and current title                                           |
| `staff_id`, `staff` | int, string                  | Master id and name                                                     |
| `price`        | decimal string                    | Service's current price in BYN                                         |
| `status`       | `"pending" \| "confirmed" \| "done"` | `pending` = awaiting confirmation; `confirmed` = upcoming confirmed; `done` = confirmed and finished |
| `confirmed_at` | ISO datetime \| null              | When the owner confirmed the record                                    |
| `confirm_by`   | ISO datetime \| null              | Deadline to confirm (`null` once confirmed)                            |

| Status | `detail`           | When                                          |
|--------|--------------------|-----------------------------------------------|
| 401    | «Требуется вход»   | No session                                    |
| 404    | «Клиент не найден» | Unknown id or belongs to another organization |

---

## 3. Редактирование карточки клиента

`PATCH /api/clients/{client_id}`. Requires the session cookie.

Send only the fields being changed. Sending `"email": null` clears the email; omitting `"email"` keeps it.
Sending `null` for `name`, `phone`, or `notes` is rejected with `422`.

```json
{
  "name": "Анна Смирнова",
  "phone": "+375291112233",
  "email": null,
  "notes": "Любит кофе без сахара"
}
```

| Field   | Type              | Rules                                         |
|---------|-------------------|-----------------------------------------------|
| `name`  | string, optional  | Trimmed, 1–100 chars                          |
| `phone` | string, optional  | `^\+375[0-9]{9}$`                             |
| `email` | string \| null, optional | Valid email or `null` to clear         |
| `notes` | string, optional  | 0–2000 chars (`""` to clear)                  |

**200**: returns the updated `ClientCard` object.

| Status | `detail`                                    | When                                            |
|--------|---------------------------------------------|-------------------------------------------------|
| 401    | «Требуется вход»                            | No session                                      |
| 404    | «Клиент не найден»                          | Unknown id or belongs to another organization   |
| 409    | «Клиент с таким телефоном уже существует»   | Another active client in the org has this phone |
| 409    | «Клиент удалён»                             | Client was already deleted                      |
| 422    | «Проверьте правильность заполнения полей»   | Validation failed                               |

---

## 4. Теги клиента

Tags are trimmed and stored lowercase (`1..20` chars, up to `10` tags per client).

### Добавить тег

`POST /api/clients/{client_id}/tags`. Requires the session cookie.

```json
{ "tag": "VIP" }
```

**200** (idempotent — adding an existing tag returns the current list):

```json
{ "tags": ["vip"] }
```

| Status | `detail`                                  | When                                   |
|--------|-------------------------------------------|----------------------------------------|
| 400    | «Нельзя добавить больше 10 тегов»         | Client already has 10 tags             |
| 401    | «Требуется вход»                          | No session                             |
| 404    | «Клиент не найден»                        | Unknown client                         |
| 409    | «Клиент удалён»                           | Client was deleted                     |
| 422    | «Проверьте правильность заполнения полей» | Empty tag or longer than 20 characters |

### Удалить тег

`DELETE /api/clients/{client_id}/tags/{tag}`. Requires the session cookie.
Case-insensitive; URL-encode special characters if needed (supports tags containing `/`).

**200** (idempotent):

```json
{ "tags": [] }
```

---

## 5. Блокировка и разблокировка клиента

Blocked clients cannot book or join the waitlist on `/b/:slug` (public endpoints return `409 «Запись недоступна. Свяжитесь с бизнесом»`) and are excluded from marketing broadcasts.

- `POST /api/clients/{client_id}/block` → **200** `ClientCard` (`blocked_at` set, idempotent)
- `POST /api/clients/{client_id}/unblock` → **200** `ClientCard` (`blocked_at: null`, idempotent)

Errors: `401 «Требуется вход»`, `404 «Клиент не найден»`, `409 «Клиент удалён»`.

---

## 6. Удаление (обезличивание) клиента

`DELETE /api/clients/{client_id}`. Requires the session cookie.

Anonymizes personal data (`name` becomes `«Удалённый клиент»`, `phone`/`email`/`telegram_chat_id`/`notes`/tags/consents cleared, `deleted_at` set) while keeping historical `records` intact for analytics. Pending visit reminders for the deleted client will be skipped automatically.

**204**: no body. Navigate back to `/app/clients` and invalidate `["/clients"]`.

Errors: `401 «Требуется вход»`, `404 «Клиент не найден»`, `409 «Клиент удалён»`.

---

## 7. Ссылка из «Заявки» на карточку клиента

`GET /api/records/pending` now includes `client_id: number` (and `client_phone: string | null`) on each item so «Заявки» can link the client's name directly to `/app/clients/${record.client_id}`.

---

## TypeScript types & examples (`src/api.ts`)

```ts
export type ClientRecordStatus = "pending" | "confirmed" | "done";

export type ClientRecord = {
  id: number;
  starts_at: string;
  ends_at: string;
  service_id: number;
  service: string;
  staff_id: number;
  staff: string;
  price: string;
  status: ClientRecordStatus;
  confirmed_at: string | null;
  confirm_by: string | null;
};

export type ClientSummary = {
  id: number;
  name: string;
  phone: string | null;
  email: string | null;
  telegram_connected: boolean;
  marketing_consent_at: string | null;
  unsubscribed_at: string | null;
  blocked_at: string | null;
  deleted_at: string | null;
  tags: string[];
  visits_count: number;
  revenue: string;
  last_visit_at: string | null;
  created_at: string;
};

export type ClientCard = ClientSummary & {
  notes: string;
  records: ClientRecord[];
};

export type ClientPatch = {
  name?: string;
  phone?: string;
  email?: string | null;
  notes?: string;
};

// List with filters
const list = await api<ClientSummary[]>("/clients?q=анна&tag=vip&has_consent=true");

// Open card
const card = await api<ClientCard>(`/clients/${id}`);

// Save profile / notes
const updated = await api<ClientCard>(`/clients/${id}`, { name, phone, email: email || null, notes }, "PATCH");

// Tags
const { tags } = await api<{ tags: string[] }>(`/clients/${id}/tags`, { tag });
const { tags: afterRemove } = await api<{ tags: string[] }>(
  `/clients/${id}/tags/${encodeURIComponent(tag)}`,
  undefined,
  "DELETE",
);

// Block / unblock / delete
await api<ClientCard>(`/clients/${id}/block`, {});
await api<ClientCard>(`/clients/${id}/unblock`, {});
await api(`/clients/${id}`, undefined, "DELETE");
```
