# Leave a review (client reviews API)

Backend implementation for leaving, viewing, and editing a client review after a visit, plus reading published reviews on a business page (ТЗ 4.2.6.3, D32, D60).

Errors come back as `{"detail": "<Russian text>"}` as usual; the frontend shows `detail` as is.
All endpoints below are public (no owner session cookie required): client actions use the signed booking `token` from `/c/:token` / `/b/:slug/done/:token`.

---

## TypeScript types (`src/api.ts`)

```ts
export type ReviewStatus = "pending" | "published" | "rejected" | "blocked";

export type ClientReview = {
  id: number;
  rating: number;
  text: string;
  status: ReviewStatus;
  can_edit: boolean;
  created_at: string;
  published_at: string | null;
};

export type PublicReview = {
  id: number;
  author_name: string;
  rating: number;
  text: string;
  created_at: string;
  published_at: string | null;
};

export type PublicReviewsPage = {
  total: number;
  average_rating: number | null;
  page: number;
  page_size: number;
  items: PublicReview[];
};
```

> **Additive change to `PublicBooking` (`GET /api/public/bookings/{token}`):**
> `ends_at: string` (UTC ISO) was added alongside `starts_at` so `/c/:token` can check whether the visit has ended (`new Date(ends_at) <= new Date()`) before showing the «Оставить отзыв» form.

---

## 1. Leave a review for a booking

### `POST /api/public/bookings/{token}/review` → `201`

**Request body:**

```json
{
  "rating": 5,
  "text": "Отличная стрижка, всё прошло вовремя!"
}
```

| Field | Type | Rules |
|---|---|---|
| `rating` | `int` | `1..5` |
| `text` | `string` | trimmed, `1..1000` characters, non-blank |

**Business rules:**
- The booking must exist (valid signed `token`, not cancelled/declined).
- The booking must be confirmed by the owner (`confirmed_at` set).
- The visit must be finished (`ends_at <= now`).
- Allowed within **30 calendar days** after `ends_at`.
- At most **1 review per booking** and **1 review per client per business within 30 calendar days**.
- New reviews are created in status `"pending"` (awaiting moderation).

**201 Response (`ClientReview`):**

```json
{
  "id": 42,
  "rating": 5,
  "text": "Отличная стрижка, всё прошло вовремя!",
  "status": "pending",
  "can_edit": true,
  "created_at": "2026-12-04T15:00:00Z",
  "published_at": null
}
```

**Errors:**

| Status | `detail` | When |
|---|---|---|
| `404` | `Ссылка недействительна` | Invalid or tampered `token` |
| `404` | `Запись отменена` | Record was cancelled or declined |
| `409` | `Отзыв можно оставить только после подтверждённого визита` | Record was not confirmed by owner |
| `409` | `Отзыв можно оставить только после окончания визита` | Visit has not ended yet (`ends_at > now`) |
| `409` | `Срок для оставления отзыва истёк` | More than 30 days passed since `ends_at` |
| `409` | `Отзыв на эту запись уже оставлен` | Review already exists for this record |
| `409` | `Можно оставить не более одного отзыва на один бизнес за 30 дней` | Client already left a review for this business in the last 30 days |
| `422` | `Проверьте правильность заполнения полей` | Invalid `rating` or blank/`>1000` `text` |

**Frontend example:**
```ts
const review = await api<ClientReview>(`/public/bookings/${token}/review`, { rating, text });
```

---

## 2. Get the review for a booking

### `GET /api/public/bookings/{token}/review` → `200`

Use this on `/c/:token` (or a dedicated review page) when the visit has ended to check whether the client already left a review and whether it can still be edited (`can_edit`).

**200 Response:** `ClientReview` (same shape as `POST` above).

**Errors:**

| Status | `detail` | When |
|---|---|---|
| `404` | `Ссылка недействительна` | Invalid or tampered `token` |
| `404` | `Запись отменена` | Record was cancelled or declined |
| `404` | `Отзыв не найден` | No review has been left for this booking yet |

**Frontend example:**
```ts
const review = await api<ClientReview>(`/public/bookings/${token}/review`);
```

---

## 3. Edit a review (within 24 hours while `pending`)

### `PATCH /api/public/bookings/{token}/review` → `200`

**Request body (at least one field required):**

```json
{
  "rating": 4,
  "text": "Всё хорошо, но пришлось немного подождать."
}
```

| Field | Type | Rules |
|---|---|---|
| `rating` | `int \| null` | optional, `1..5` |
| `text` | `string \| null` | optional, trimmed `1..1000` characters, non-blank |

**200 Response:** updated `ClientReview`.

**Errors:**

| Status | `detail` | When |
|---|---|---|
| `400` | `Укажите оценку или текст отзыва` | Both `rating` and `text` omitted/null |
| `404` | `Ссылка недействительна` / `Запись отменена` / `Отзыв не найден` | Bad token, deleted record, or no review |
| `409` | `Отзыв уже прошёл модерацию и недоступен для редактирования` | Review status is not `"pending"` |
| `409` | `Редактировать отзыв можно только в течение 24 часов после отправки` | More than 24 hours passed since `created_at` |
| `422` | `Проверьте правильность заполнения полей` | Invalid `rating` or `text` |

**Frontend example:**
```ts
const updated = await api<ClientReview>(`/public/bookings/${token}/review`, { rating, text }, "PATCH");
```

---

## 4. List published reviews of a business

### `GET /api/public/{slug}/reviews?page=1` → `200`

Returns only `published` reviews ordered newest first (`published_at DESC`), **10 reviews per page**.
- `average_rating` is rounded to 1 decimal place and is **`null` when `total < 3`** (ТЗ D32).
- If the author's client record was deleted, `author_name` is `"Клиент"` (ТЗ 4.1.5.4).

**Query parameters:**
- `page`: integer `>= 1` (default `1`).

**200 Response (`PublicReviewsPage`):**

```json
{
  "total": 12,
  "average_rating": 4.9,
  "page": 1,
  "page_size": 10,
  "items": [
    {
      "id": 42,
      "author_name": "Анна",
      "rating": 5,
      "text": "Отличная стрижка, всё прошло вовремя!",
      "created_at": "2026-12-04T15:00:00Z",
      "published_at": "2026-12-04T16:10:00Z"
    }
  ]
}
```

**Errors:**

| Status | `detail` | When |
|---|---|---|
| `404` | `Организация не найдена` | Unknown `slug` |
| `422` | `Проверьте правильность заполнения полей` | `page < 1` or non-integer |

**Frontend example:**
```ts
const reviews = await api<PublicReviewsPage>(`/public/${slug}/reviews?page=${page}`);
```
