# API Specification & Frontend Integration Guide

> **Audience**: Frontend Engineers & API Consumers
> **API Version**: `v1`
> **Base URL**: `http://localhost:8000/api/v1`
> **Interactive docs**: `http://localhost:8000/docs`

Send `Authorization: Bearer <access_token>` on every route that is not listed as public. The organization of an `admin` or `staff` user always comes from the token.

---

## 1. Booking flow

```mermaid
sequenceDiagram
    actor User
    participant App as Frontend
    participant API as /api/v1
    actor Admin

    User->>App: Opens a business
    App->>API: GET /organizations/{id}
    App->>API: GET /services?organization_id={id}
    App->>API: GET /personnel/{id}/portfolio
    User->>App: Picks a day
    App->>API: GET /availability?service_id=&day=
    API-->>App: Slot list

    User->>App: Books, chooses on_site or prepaid
    App->>API: POST /bookings
    alt Slot free
        API-->>App: 201 held + SetupIntent + confirm_until_msk
        App->>App: Stripe.js confirmSetup
    else Slot taken
        API-->>App: 409
    end

    Note over App: The master sees the new appointment. The admin sees the Moscow deadline.
    Admin->>API: POST /bookings/{id}/status/confirmed
    alt Card charged
        API-->>Admin: 200 confirmed
    else No funds
        API-->>Admin: 200 cancelled
    end

    Note over API: The worker sends mail, audit, and calendar updates.
```

A new booking is `held` until an admin confirms it. The confirmation deadline is `now + 0.9 * (start - now)`: ninety percent of the time left until the visit. `held_until` is that instant in UTC. `confirm_until_msk` is the same instant in Europe/Moscow — show the admin that clock time. When the deadline passes, the worker cancels the booking (`cancelled_by=system`, `cancellation_reason=confirmation_timeout`) and the slot is free.

The client names the payment method up front and saves a card (SetupIntent). Saving the card does not confirm the booking and does not take money. The admin's confirm request is the only charge. `on_site` charges the platform fee; the service is paid at the venue. `prepaid` charges the service plus the platform fee. A declined charge cancels the booking.

---

## 2. Conventions

### 2.1 Pagination

Collection endpoints return:

```json
{
  "items": [],
  "next_cursor": "MjAyNi0wOS0yMlQxMjo0NjoyMC4wMDBafDgyYjNmMDc4...",
  "limit": 50
}
```

`limit` defaults to 50 and maxes at 200. Pass `next_cursor` back as `cursor`. `null` means the last page.

### 2.2 Errors

```json
{ "detail": "Descriptive error message" }
```

| Status | When |
| --- | --- |
| 200 / 201 / 202 / 204 | Success. 202 is a queued AI generation. |
| 400 | Malformed webhook body, or an uncategorised domain error |
| 401 | Missing or invalid token. `WWW-Authenticate: Bearer` |
| 402 | Unpaid organization subscription, or a client action that needs AI Result |
| 403 | Authenticated, wrong role, or a bad webhook secret (Telegram) |
| 404 | Unknown id, or a resource in another organization |
| 409 | Slot taken, illegal status change, duplicate phone or e-mail |
| 422 | Business-rule or schema validation |
| 429 | Rate limit (`Retry-After`) or the AI monthly quota |
| 502 | Stripe, storage, or another provider failed |
| 503 | `GET /health/ready` and the database did not answer |

### 2.3 Tracing

Every response includes `X-Request-ID`. A value sent by the client is kept.

---

## 3. Health

| Method | Path | Meaning |
| --- | --- | --- |
| `GET` | `/health`, `/health/live` | Process is up. Does not touch the database. |
| `GET` | `/health/ready` | `SELECT 1`. Body `{"status":"ok","version":"v1","timestamp":"..."}`, or 503 `status=unavailable`. |

---

## 4. Organizations

There is no public `POST /organizations`. A business is created only by `POST /auth/register/business`.

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/organizations` | `admin` / `staff`. One-item page: their own organization. |
| `PATCH` | `/organizations/me` | `admin`. `name`, `timezone`, `slot_step_minutes`, `min_lead_minutes`, `address`. `address: null` clears it. |
| `GET` | `/organizations/{id}` | Public storefront. |
| `PATCH` | `/organizations/{id}/settings` | `admin`. `slot_step_minutes` ∈ {5,10,15,20,30,60}, `min_lead_minutes` ≥ 0. |
| `POST` | `/organizations/{id}/invitations` | `admin`. `{"email","personnel_id"}`. Mail contains `{FRONTEND_URL}/accept-invitation?token=...` (default 72 h). 409 if the e-mail is already registered. |
| `DELETE` | `/organizations/{id}` | `admin`. Archives the organization: live bookings cancelled with `organization_deleted`, accounts disabled, orphan client profiles erased, payments kept. |

`PATCH` sends only the fields that change. An empty body or an unknown field is 422.

`address` is on every organization body (`GET /organizations`, `GET /organizations/{id}`, `PATCH /organizations/me`, `PATCH /organizations/{id}/settings`). It is `null` until set at `POST /auth/register/business` or by an admin via `PATCH /organizations/me`. `country` is an ISO 3166-1 alpha-2 code. `formatted` is the line to show; when it is omitted the server joins the non-empty parts (street, building, apartment, city, region, postal code).

```json
{
  "address": {
    "country": "BY",
    "region": null,
    "city": "Минск",
    "street": "ул. Немига",
    "building": "5",
    "apartment": null,
    "postal_code": "220004",
    "formatted": "ул. Немига, 5, Минск"
  }
}
```

---

## 5. Catalog (`/services`)

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| `POST` | `/services` | `admin` | Body includes `organization_id` (must be the caller's), `name`, `duration_minutes`, `cost`, `currency`. |
| `GET` | `/services` | Public | `organization_id` selects the storefront for anonymous callers and is ignored for signed-in `admin` / `staff`. Filters: `active`, `q` (name substring), `limit`, `cursor`. |
| `GET` | `/services/{id}` | Public | |
| `PATCH` | `/services/{id}` | `admin` | `name`, `duration_minutes`, `cost`, `active`. A new cost or duration bumps `version`. A new duration moves future live bookings; 409 if that overlaps the master's next booking. Price snapshots on existing bookings stay. |
| `DELETE` | `/services/{id}` | `admin` | Soft delete. History stays; new bookings are refused. |

---

## 6. Personnel, schedule, portfolio

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/personnel` | `admin`. Optional `email`: the master is invited to each of their bookings in the business Google Calendar (skipped when the master connected their own calendar). |
| `GET` | `/personnel` | Public, same `organization_id` rule as services |
| `GET` | `/personnel/{id}` | Public. Includes `rating_avg` and `rating_count`. `email` is `null` unless the caller is the organization's admin (same for the listing). |
| `PATCH` | `/personnel/{id}` | `admin`. `name`, `bio`, `email` (`null` removes it). |
| `DELETE` | `/personnel/{id}` | `admin`. 409 while live future bookings exist. Disables the staff account. |
| `PUT` | `/personnel/{id}/services` | `admin`. `{"service_ids":[...]}` replaces the set. 409 if a removed service still has live future bookings. |
| `DELETE` | `/personnel/{id}/services/{service_id}` | `admin` |
| `GET` | `/personnel/{id}/reviews` | Public. Published reviews, newest first, author is a first name. |
| `GET` | `/personnel/{id}/working-hours` | `admin` / `staff` of that organization |
| `PUT` | `/personnel/{id}/working-hours` | `admin`. Replaces the week: `{"hours":[{"weekday","work_start","work_end"}]}`. Weekday 0 is Monday. |
| `DELETE` | `/personnel/{id}/working-hours/{entry_id}` | `admin` |
| `GET` | `/personnel/{id}/schedule-exceptions` | `admin` / `staff`. Optional `from_day`, `to_day`. |
| `POST` | `/personnel/{id}/schedule-exceptions` | `admin`. Day off (`unavailable: true`) or alternate hours. 409 if active bookings would fall outside. |
| `DELETE` | `/personnel/{id}/schedule-exceptions/{id}` | `admin` |
| `GET` | `/personnel/{id}/portfolio` | Public, ordered by `position`. |
| `POST` | `/personnel/{id}/portfolio/upload-url` | `admin`, or the master themselves. Presigned POST for a JPEG or PNG. |
| `POST` | `/personnel/{id}/portfolio` | Same. Confirms the upload; type is taken from the bytes and EXIF is stripped. |
| `PATCH` / `DELETE` | `/personnel/{id}/portfolio/{item_id}` | Same. |

---

## 7. Customers

`admin` and `staff` only. The list is this organization's client base.

| Method | Path | Notes |
| --- | --- | --- |
| `POST` | `/customers` | `first_name`, `last_name`, `phone`, `email`. Phone is stored as E.164. An existing global profile is reused and linked. 409 if already in this client base. |
| `GET` | `/customers` | `phone` (exact, any format) and `q` (every word must match first name, last name, or e-mail). |
| `GET` | `/customers/{id}` | 404 outside this organization. |
| `PATCH` | `/customers/{id}` | `first_name`, `last_name`, `phone`, `email`. `email` may be null. 409 when the client has their own account or also belongs to another business. |
| `DELETE` | `/customers/{id}` | 409 while they have active bookings. Unlinks them. The profile is erased only when no other business uses it, which frees the phone. |

A customer who books at a business is linked automatically.

---

## 8. Availability

`GET /availability?service_id=&day=`

`day` is `YYYY-MM-DD` in the organization's timezone. The response is an array, not a page. An empty day is `[]`. Each slot is `{personnel_id, start, end}`: `start` and `end` are ISO 8601 with the organization's offset, and the slot is as long as the service.

The server builds that list from working hours, schedule exceptions, existing bookings, the past, and `min_lead_minutes`. When a master has connected their own Google Calendar, that calendar's busy time is removed in the same calculation. The events themselves are not returned. A master without a calendar still has slots. If their calendar is connected but Google cannot be read, that master is left out for the day rather than offering time that might already be taken. Public.

---

## 9. Bookings

### Create

`POST /bookings` — `customer`, `staff`, or `admin`.

```json
{
  "customer_id": "...",
  "service_id": "...",
  "personnel_id": "...",
  "start": "2026-10-01T09:00:00Z",
  "payment_type": "on_site",
  "remember_card": false
}
```

The user fee is 0.99 in the service currency, or 3.5% of the service price when that percent is greater than 0.99. Catalogue prices are in BYN, so the floor is 0.99 BYN.

`payment_type` is required: `on_site` (на месте) or `prepaid` (заранее). The client pays exactly once, and only when an admin confirms:

| `payment_type` | Charged once | `total_amount` |
| --- | --- | --- |
| `on_site` | platform fee | the fee. The service is paid at the venue. |
| `prepaid` | service + platform fee | service + fee, as a destination charge. The fee is `application_fee_amount`. |

A customer may only book with their own `customer_id`. Staff and admin may only book a client already in their organization, for a service of that organization. The master sees the new appointment as soon as it is `held`.

`201` is a `held` booking plus `held_until`, `confirm_until_msk`, money snapshot fields (`service_amount`, `platform_fee_amount`, `total_amount`, `currency` of the service), and `payment`:

```json
{ "intent_type": "setup_intent", "client_secret": "seti_..._secret_..." }
```

Confirm the SetupIntent with Stripe.js `confirmSetup`. 409 when the slot is taken. 402 when the organization's subscription blocks new bookings or online payments are not enabled on Connect.

### Read

`GET /bookings` and `GET /bookings/{id}`.

Filters, all combinable with `limit` and `cursor`: `status` (repeat the parameter), `personnel_id`, `customer_id`, `from` (inclusive) and `to` (exclusive) on the start time. Sorted by start time. A customer or master can only narrow their own scope. Another organization's booking is 404.

### Status

`POST /bookings/{id}/status/{status}`

| Target | From | Who |
| --- | --- | --- |
| `confirmed` | `held`, and before `held_until` | `admin`. Charges the saved card once. No card yet is 409. A declined charge cancels the booking and returns that cancelled row. |
| `cancelled` | `held` or `confirmed` | customer (own), `admin`. Also the worker, when the confirmation window ends or the charge fails. |
| `completed` | `confirmed`, and the visit has started | `staff` (own) and `admin` |
| `no_show` | `confirmed`, and the visit has started | `staff` (own) and `admin` |

`held` and `expired` are not manual targets (422). Confirming after `held_until` is 409 and cancels the booking (`confirmation_timeout`).

`POST /bookings/{id}/cancel` with optional `{"reason":"..."}` sets `cancelled_at`, `cancelled_by` (`customer | business | system`), and `cancellation_reason`. `DELETE /bookings/{id}` is the same transition and returns 204. Rows are not removed.

`POST /bookings/{id}/reschedule` with `start` (query or JSON). Customer (own) and `admin`. Same slot rules as create.

`POST /bookings/{id}/review` — customer, own booking, `{"rating":1-5,"comment"?}`. 201. 422 unless the visit is `completed` and ended at most two days ago. 409 for a second review. Reviews are not editable.

`POST /reviews/{id}/hide` — `admin`. Recalculates the master's rating.

---

## 10. Notifications

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/notifications` | `admin`. In-app log for the organization. |
| `GET` / `PUT` | `/notifications/preferences` | Any signed-in user (`admin`, `staff`, `customer`). `email_enabled`, `telegram_enabled`, `reminder_leads` (minutes before a visit to be reminded at: any of `4320`, `1440`, `720`, `180`, `60`, 1 to 3 values, default `[1440]`; omit on `PUT` to keep the choice; 422 otherwise). The response also has `telegram_linked`. |
| `POST` | `/notifications/telegram/link` | Any signed-in user. Returns `{deep_link, expires_in}`: an `https://t.me/<bot>?start=<token>` link, valid for 15 minutes and for one use. 409 when the bot is not configured. |
| `DELETE` | `/notifications/telegram/link` | Any signed-in user. Unlinks the Telegram chat. 204. |

A booking event is delivered to the client, to the booking's master, and to every admin of the organization, each on the channels they have enabled. Telegram is used only after the user linked a chat; e-mail and Telegram are independent, and one failing does not affect the other. Messages to staff carry the client's name but never their phone or e-mail.

Messages are queued; the worker sends them. This API does not.

---

## 11. Integrations

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/integrations/calendar-events` | `admin` |
| `GET` | `/integrations/google/connect` | `admin` or `staff`. Returns `{url}` for Google consent. An admin connects the business calendar; a master connects their own. Requires `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `TOKEN_ENCRYPTION_KEY`. 409 if any are missing. |
| `GET` | `/integrations/google/callback` | Google redirect. Not in the OpenAPI schema. Lands on `{FRONTEND_URL}/settings?tab=calendar&google=connected` (or `google=denied`). |
| `GET` | `/integrations/google/status` | `admin` or `staff`. `{configured, connected, scope}`. `configured` is true when the three Google env vars above are set. `scope` is `business` (admin calendar) or `personal` (master). |
| `DELETE` | `/integrations/google` | `admin` or `staff`. 204. |

---

## 12. Audit and analytics

`admin` only. "Today" and "month" use the organization timezone.

| Method | Path | Body |
| --- | --- | --- |
| `GET` | `/audit` | Page of `{event, data, occurred_at}`. |
| `GET` | `/analytics/dashboard` | `today_bookings`, `monthly_revenue` (completed visits), `new_customers`, `occupancy_rate` (0–1). |
| `GET` | `/analytics/revenue?month=YYYY-MM` | Total plus `breakdown_by_service` and `breakdown_by_day`. Single currency: the dominant one. |
| `GET` | `/analytics/bookings?from_date=&to_date=` | Counts per status, including `no_show` and `expired`. Default is the current month. Max 366 days. |

---

## 13. Billing

`admin` only. Card data never hits this API. Subscription state arrives through `POST /webhooks/stripe`.

The organization pays monthly in USD: **$15** for the administrator, **$3** for each live master, **$0.50** for each live catalogue service. A catalogue service belongs to exactly one master. Adding or retiring a master or a service changes `monthly_amount` immediately and updates the Stripe subscription. There is no seat cap. A retired service stops costing $0.50; deactivating one does not.

The client pays separately: the platform fee (ПС) once per booked service, in the service currency, and an optional AI Result subscription.

| Method | Path | Result |
| --- | --- | --- |
| `GET` | `/billing/subscription` | `status` (`trialing`, `active`, `past_due`, `unpaid`, `canceled`), `base_amount`, `personnel_count` / `personnel_unit_amount` / `personnel_amount`, `service_count` / `service_unit_amount` / `service_amount` (the plan, not usage), `monthly_amount`, `currency` (`USD`), `plan_chosen`, `used_personnel` / `used_services`, `plan_change_available`, `next_plan_change_at`, trial end, overdue days, penalty. Overdue scale: 0–6 days +20%, 7–13 +40%, 14–27 +60%, 28+ the organization is deleted. |
| `PUT` | `/billing/plan` | `{personnel, services}` — the fixed plan; returns the subscription. Once per subscription month (months run from the end of the trial); the first choice is free. 409 below what is in use or when this month's change is spent. |
| `GET` | `/billing/invoices` | List, not a cursor page. |
| `POST` | `/billing/invoices/{id}/pay` | Charges the default payment method. |
| `POST` | `/billing/payment-method` | 201 `{url}` — Stripe Checkout in setup mode. |
| `POST` | `/billing/connect/onboarding-link` | `{url}` for Stripe Connect. |
| `GET` | `/billing/connect/status` | `connected`, `charges_enabled`, `payouts_enabled`. |

---

## 14. AI Result

`customer` only. Optional. The subscription is **29.99 BYN / month** (`price_amount` and `currency` on `GET /ai/subscription`, whether or not it is active; set by `AI_RESULT_AMOUNT` / `AI_RESULT_CURRENCY`). Generation needs that subscription. The monthly quota is `AI_MONTHLY_QUOTA` (default 70).

| Method | Path | Result |
| --- | --- | --- |
| `POST` | `/ai/subscription/checkout` | `{url}` for Stripe Checkout. 409 if the price is not configured. |
| `GET` | `/ai/subscription` | Current subscription status. |
| `POST` | `/ai/upload-url` | Presigned upload of the client's photo. |
| `POST` | `/ai/generations` | 202 `{id, status:"queued", ...}`. The model does only what is asked. Body: `prompt` (3–1000 chars; may be empty when `references` are given), optional `service_id`, optional `source_storage_key` (the client's photo; **without it the request is plain text-to-image** and the words go to the model as written), optional `references`: up to 3 `{storage_key, take}` where `take` lists the elements to copy from that photo (`hairstyle`, `hair_color`, `beard`, `brows`, `lashes`, `makeup`, `nails`; at least one — nothing else is taken from it), optional `elements`: what the words are about (same list). References and `elements` need `source_storage_key`. With a photo, `consent_photo_processing: true` is required and all photos are deleted after the job. Where the element can be located (hair, beard, brows, lashes, make-up) the rest of the photo is restored pixel for pixel from the original; nails are constrained by the prompt only. |
| `GET` | `/ai/generations/{id}` | Poll until `succeeded` (`result_url`) or `failed`. |

402 without a subscription. 429 when the quota is spent. The original photo is deleted after the job finishes.

---

## 15. Webhooks

Public. Authenticated by signature, not by a user token. Return quickly; the worker does the work.

| Method | Path | Check |
| --- | --- | --- |
| `POST` | `/webhooks/stripe` | `Stripe-Signature`. 400 if invalid. Body `{"received":true,"duplicate":false}`. Duplicate event ids are stored once. |
| `POST` | `/webhooks/telegram` | `X-Telegram-Bot-Api-Secret-Token`. 403 if missing or wrong, 400 for a body that is not a JSON object. The update is stored and acknowledged with 200; the worker processes it. A redelivered `update_id` is ignored. |

---

## 16. Authentication (`/auth`)

`role` and `organization_id` cannot be chosen by the caller.

| Method | Path | Body |
| --- | --- | --- |
| `POST` | `/auth/register/business` | `organization_name`, `timezone`, `email`, `password`, optional `address`. Creates the organization and its `admin`. 201 `UserResponse`. |
| `POST` | `/auth/register/customer` | `first_name`, `last_name`, `phone`, `email`, `password`. 409 if that phone already has a profile. |
| `POST` | `/auth/accept-invitation` | `token`, `password`. Creates the `staff` user on the invited master. Invalid, expired, or used token → 422. |
| `POST` | `/auth/login` | `email`, `password` → `{access_token, refresh_token, token_type:"bearer"}`. |
| `POST` | `/auth/refresh` | `refresh_token`. Rotates that token only. Reusing an already-used refresh token revokes every session. |
| `DELETE` | `/auth/sessions/current` | `{"refresh_token"}`. 204, idempotent. |
| `POST` | `/auth/sessions/revoke-all` | Bearer. 204. |
| `GET` | `/auth/me` | `UserResponse`. |
| `PATCH` | `/auth/me` | `current_password` plus `email` and/or `new_password`. A new password revokes every session. A new e-mail is applied only after confirm. Wrong password → 422. |
| `POST` | `/auth/me/email/confirm` | `{"token"}` from the link sent to the new address. 409 if that address is taken. Revokes all sessions. |
| `DELETE` | `/auth/me` | Customer: live bookings cancelled, profile anonymised. Staff: account disabled. Last admin: 409. |
| `POST` | `/auth/forgot-password` | `{"email"}`. Always 202. |
| `POST` | `/auth/reset-password` | `token`, `new_password`. |

`UserResponse`: `id`, `email`, `organization_id`, `role`, `customer_id`, `personnel_id`, `is_active`, `created_at`.

Passwords are 10–72 UTF-8 bytes. Common and sequential passwords are 422. E-mail is stored lower-case. Phones are E.164, so `+380 50 123 45 67` and `380501234567` are the same number.

---

## 17. Access control

Missing or invalid token → 401. Wrong role → 403. Another tenant's resource → 404.

| Resource | Public | customer | staff | admin |
| --- | --- | --- | --- | --- |
| `GET /services`, `GET /personnel`, `GET /availability`, `GET /organizations/{id}`, portfolio list, reviews list, `/health` | yes | yes | yes | yes |
| `POST /bookings` | — | own `customer_id` | clients of own org | clients of own org |
| `GET /bookings` | — | own | own, as master | whole organization |
| Status transitions | — | cancel own | `completed` / `no_show` of own | confirm, cancel, `completed`, `no_show` |
| Reschedule | — | own | — | yes |
| Review a completed visit | — | own | — | hide (`POST /reviews/{id}/hide`) |
| Catalog, personnel, invitations, working hours write, settings, analytics, billing, audit, notification log | — | — | — | yes |
| Working-hours and exception reads | — | — | own org | yes |
| Portfolio write | — | — | own profile | any master in the org |
| Google connect / status / disconnect | — | — | own calendar | business calendar |
| `GET /organizations` | — | — | own | own |
| Customer CRUD | — | — | own org | own org |
| Notification preferences, Telegram link | — | yes | yes | yes |
| AI | — | yes | — | — |

---

## 18. Rate limits

429 includes `Retry-After`.

| Scope | Limit |
| --- | --- |
| Every endpoint, per IP | `RATE_LIMIT_DEFAULT` (100/minute) |
| `POST /auth/login` | 5/minute per IP and 10/hour per e-mail |
| `POST /auth/forgot-password` | 3/minute per IP |
| `POST /auth/register/*`, `POST /auth/accept-invitation` | 10/minute per IP |

The default counter store is in-memory per process. Use one API worker, or set `RATE_LIMIT_STORAGE_URI` to Redis. Behind a proxy, run uvicorn with `--proxy-headers` and `FORWARDED_ALLOW_IPS` set to the proxy address.


## Slot watches ("tell me when this time is free")

A client who wants a date and time that is already taken asks to be told when it frees up.

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| `POST` | `/slot-watches` | `customer` | `service_id`, optional `personnel_id`, `window_start`, `window_end` (timezone-aware; equal for one exact slot, at most 24 h apart for a range). 201 `SlotWatch`; 409 when a slot in the window is free right now (book it instead); 422 for a past / reversed / too long / more than 60 days ahead window; 429 after 10 active watches. |
| `GET` | `/slot-watches` | `customer` | Own watches, newest first: `id`, `service_id`, `personnel_id`, `window_start`, `window_end`, `status` (`active` / `notified` / `cancelled` / `expired`), `created_at`, `notified_at`. |
| `DELETE` | `/slot-watches/{id}` | `customer` | Stop waiting. 204; 404 for somebody else's or a finished watch. |

When a bookable slot appears inside the window (a booking was cancelled, expired or moved, or the
schedule changed), the worker sends one Telegram message (if a chat is linked and Telegram is on)
and one e-mail with a link to `/book?org=&service=&personnel=`, and the watch becomes `notified`.
A window that passes becomes `expired`.
