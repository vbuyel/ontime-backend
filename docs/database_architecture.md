# Database Architecture & Persistence Layer Guide

> **Audience**: Data Engineers & Database Administrators
> **Engine**: PostgreSQL 16+ (`btree_gist`, `pg_trgm`)
> **Access**: SQLAlchemy 2.0 and `psycopg` 3
> **Migrations**: Alembic (`alembic upgrade head`)

The schema is 31 tables. Tenant data hangs off `organizations`. Customer profiles are global and linked to a business through `organization_customers`. Money, reviews, and bookings are never hard-deleted; organizations, services, personnel, and customer profiles use `deleted_at`.

---

## 1. Relationships

```mermaid
erDiagram
    organizations ||--o{ services : owns
    organizations ||--o{ personnel : employs
    organizations ||--o{ users : authenticates
    organizations ||--o{ bookings : hosts
    organizations ||--|| subscriptions : billed
    organizations ||--o{ invoices : billed
    organizations ||--o{ organization_customers : "client base"

    personnel ||--o{ working_hours : schedule
    personnel ||--o{ schedule_exceptions : overrides
    personnel ||--o{ portfolio_items : showcases
    personnel ||--o{ personnel_services : performs
    services ||--o{ personnel_services : assigned

    customer_profiles ||--o{ organization_customers : member
    customer_profiles ||--o{ bookings : reserves
    customer_profiles ||--o| users : account
    customer_profiles ||--o{ reviews : writes
    customer_profiles ||--o| notification_preferences : channels
    customer_profiles ||--o{ ai_generations : requests
    customer_profiles ||--o{ customer_subscriptions : "AI plan"

    bookings ||--o| reviews : rated
    bookings ||--o{ notifications : triggers
    bookings ||--o{ calendar_syncs : synced
    bookings ||--o{ payment_transactions : charged

    users ||--o{ refresh_tokens : sessions
    users ||--o{ password_reset_tokens : resets
    users ||--o{ email_change_tokens : "email change"
    users ||--o| google_oauth_tokens : calendar
    personnel ||--o{ invitations : invited
```

`domain_outbox`, `audit_log`, `stripe_events`, `google_oauth_states`, `telegram_link_tokens`, `telegram_updates`, and `telegram_message_map` are operational tables. They are described in section 3.

---

## 2. Invariants enforced in PostgreSQL

### 2.1 Composite foreign keys

A booking cannot point at another tenant's service or master:

```sql
FOREIGN KEY (organization_id, service_id)
    REFERENCES services (organization_id, id)

FOREIGN KEY (organization_id, personnel_id)
    REFERENCES personnel (organization_id, id)
```

The same pair of composite keys binds `personnel_services`. Reviews use `(organization_id, personnel_id) → personnel`.

### 2.2 No double booking

```sql
ALTER TABLE bookings
ADD CONSTRAINT ex_bookings_personnel_active_overlap
EXCLUDE USING gist (
    personnel_id WITH =,
    tstzrange(starts_at, ends_at, '[)') WITH &&
)
WHERE (status IN ('held', 'confirmed'));
```

`cancelled`, `completed`, `expired`, and `no_show` release the range. The repository turns `ExclusionViolation` into `SlotConflictError`.

### 2.3 Booking checks

- `ck_bookings_range`: `starts_at < ends_at`
- `ck_bookings_price`: `price_amount >= 0`
- `ck_bookings_status`: `held | confirmed | cancelled | completed | expired | no_show`
- `ck_bookings_held_until`: a `held` row must have `held_until`
- `ck_bookings_cancelled_by`: `customer | business | system` or null
- `ck_bookings_payment_type`: `on_site | prepaid`
- `ck_bookings_payment_status`: `not_required | pending | authorized | fee_pending | paid | fee_paid | failed | refunded`

Price and fee amounts are snapshotted on the booking. Later catalog edits do not rewrite them.

### 2.4 Transactional outbox

`domain_outbox` is inserted in the same transaction as the aggregate write. Columns that the relay uses:

| Column | Role |
| --- | --- |
| `published_at` | Set when every subscriber has run |
| `attempts`, `last_error`, `next_attempt_at` | Back-off |
| `dead_at` | Dead-letter after the attempt cap |

`ix_outbox_pending` covers unpublished, non-dead rows ordered by `next_attempt_at`. `ix_outbox_published` serves the retention purge.

### 2.5 E-mail queue

`notifications` is both the in-app log and the outbound mail queue.

- `channel = 'internal'` is written already `sent`.
- `channel = 'email'` moves `queued → sent | failed`.
- `dedupe_key` is unique, so a redelivered outbox event does not send twice.
- `ix_notifications_email_queue` is a partial index on queued mail.

### 2.6 Soft delete and phone uniqueness

`organizations`, `services`, `personnel`, and `customer_profiles` carry `deleted_at`. The phone unique index is partial:

```sql
CREATE UNIQUE INDEX uq_customer_profiles_phone_active
    ON customer_profiles (phone)
    WHERE deleted_at IS NULL;
```

An anonymised profile frees the number. `payment_transactions` use `ON DELETE RESTRICT` on booking, customer, and organization.

### 2.7 Role shape on `users`

- `ck_users_role`: `admin | staff | customer`
- `customer` requires `customer_id` and has `organization_id` null
- `staff` requires `personnel_id`
- `admin` and `staff` require `organization_id`
- `email`, `customer_id`, and `personnel_id` are unique

---

## 3. Table catalog

### Scheduling

| Table | Purpose | Notable columns |
| --- | --- | --- |
| `organizations` | Tenant root | `timezone`, `slot_step_minutes` (5/10/15/20/30/60), `min_lead_minutes`, `address` (JSONB, null until set), Stripe Connect flags, `deleted_at`. Monthly bill is $15 + $3 per live master + $0.50 per live service. |
| `services` | Catalog item | `duration_minutes`, `cost`, `currency`, `version`, `active`, `deleted_at` |
| `personnel` | Master | `bio`, `rating_avg`, `rating_count`, `deleted_at` |
| `personnel_services` | Which master performs which service | PK `(organization_id, personnel_id, service_id)` |
| `working_hours` | Weekly hours, weekday 0 = Monday | unique `(personnel_id, weekday)` |
| `schedule_exceptions` | One date off or alternate hours | unique `(personnel_id, day)` |
| `bookings` | Appointment plus money snapshot | status, hold expiry, cancellation, payment columns in §2.3 |
| `customer_profiles` | Global person | E.164 `phone`, optional `email`, `stripe_customer_id` |
| `organization_customers` | A business's client list | PK `(organization_id, customer_id)`, `notes` |

### Identity

| Table | Purpose |
| --- | --- |
| `users` | Sign-in account. Role links it to an organization, a customer, or a master. |
| `refresh_tokens` | Hashed refresh tokens. Rotation revokes the presented row. |
| `password_reset_tokens` | Single-use reset hashes. |
| `email_change_tokens` | Pending new address, confirmed from that address. |
| `invitations` | Staff invite. `role` is constrained to `staff`. Token stored as a hash. |

### Activity produced by the worker

| Table | Purpose |
| --- | --- |
| `domain_outbox` | Durable domain events. See §2.4. |
| `notifications` | In-app log and e-mail queue. See §2.5. |
| `calendar_syncs` | Record that a booking was pushed to a calendar (`provider_event_id`). |
| `audit_log` | `event` + JSON `data`, optional `actor_user_id`. |
| `reviews` | One row per booking (`uq_reviews_booking`). `rating` 1–5, `status` `published` or `hidden`. |

### Money and billing

| Table | Purpose |
| --- | --- |
| `payment_transactions` | One charge or refund. `kind` is `full_payment`, `platform_fee`, or `refund`. `idempotency_key` is unique. At most one succeeded non-refund row per `(booking_id, kind)`. |
| `subscriptions` | One row per organization. Status `trialing | active | past_due | unpaid | canceled`. The monthly amount is not stored: it is $20 + $5 per live master + $1 per live service. |
| `invoices` | Platform invoices. Unique `stripe_invoice_id`. |
| `stripe_events` | Webhook intake. Primary key is the Stripe event id, so delivery is idempotent. `processed_at` is set by the worker. |
| `customer_subscriptions` | A customer's AI-plan subscription, mirrored from Stripe. |

### Media, calendar, messengers

| Table | Purpose |
| --- | --- |
| `portfolio_items` | Image `storage_key` and `position` per master. Position unique is deferred. |
| `ai_generations` | Queue: `queued | running | succeeded | failed`. Partial index on queued rows. |
| `google_oauth_tokens` | Fernet-encrypted access and refresh tokens. One row per user. `personnel_id` null means the business calendar. |
| `google_oauth_states` | Short-lived OAuth `state`. |
| `notification_preferences` | Per user (any role): `email_enabled`, `telegram_enabled`, `reminder_leads` (`integer[]`, minutes before a visit; `NULL` = 24 h). No row means both on. |
| `slot_watches` | A client's wish for a busy date and time: service, optional master, `window_start`..`window_end`, `status` `active` → `notified` / `cancelled` / `expired`. Deleted with the client profile or organization. |
| `booking_attendance` | One row per booking whose client pressed «Приду» under a reminder. Deleted with the booking. |
| `telegram_bindings` | One Telegram chat per user (`user_id` PK) and one user per chat (`chat_id` unique). Its presence is the Telegram opt-in. |
| `telegram_link_tokens` | One-time deep-link tokens, stored as a SHA-256 hash. One pending token per user, 15 minutes. |
| `telegram_updates` | Seen Telegram `update_id` values: Telegram redelivers until it gets a 2xx. |
| `telegram_message_map` | Support routing: `(admin_chat_id, admin_message_id)` to the user's chat. Message ids are only unique per chat, hence the composite key. Pruned after 30 days. |

`notifications.channel` is `internal`, `email` or `telegram`. The e-mail and Telegram rows form two queues (`queued` to `sent` or `failed`); `recipient` is the address or the chat id. Erasure deactivates a user instead of deleting the row, so `deactivate_users` removes the binding, link tokens and preferences explicitly.

Objects themselves live in S3-compatible storage (RustFS in Compose). The database stores keys only.

---

## 4. Indexes that back the API

Keyset pagination and availability avoid `OFFSET`.

- `ix_bookings_org_start` `(organization_id, starts_at)` — booking lists and reports
- `ix_bookings_personnel_start`, `ix_bookings_customer_start` — scoped lists
- `ix_bookings_active_personnel_window` partial `(personnel_id, starts_at, ends_at) WHERE status IN ('held','confirmed')` — slot search
- `ix_services_org_created_id`, `ix_personnel_org_created_id` — catalog and staff pages
- GIN `pg_trgm` on `services.name` and on `customer_profiles.first_name`, `last_name`, `email` — the `q` search parameter
- Unique hashes: `ix_refresh_tokens_hash`, `ix_password_reset_tokens_hash`, `ix_email_change_tokens_hash`, `ix_invitations_token_hash`

Booking list cursor predicate (start time, not `created_at`):

```sql
WHERE organization_id = :org_id
  AND (starts_at, id) > (:cursor_start, :cursor_id)
ORDER BY starts_at, id
LIMIT :limit + 1;
```

Other collections use `(created_at, id)`.

---

## 5. Operations

```bash
alembic upgrade head
alembic current
alembic revision --autogenerate -m "describe the change"
```

`python -m database.verify` checks connectivity, CRUD, the exclusion constraint, the outbox write, and password hashing against a live database.
