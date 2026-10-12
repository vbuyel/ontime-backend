# Telegram bot: push notifications + tech support — implementation plan

> **Status: implemented.** Phases 0–8 are done; the behaviour is documented in
> `backend_architecture.md` section 5, `api.md` section 10 and
> `database_architecture.md`. This file keeps the reasoning.
>
> One bot, one webhook, two capabilities: booking notifications delivered to
> Telegram **in addition to** e-mail, and two-way tech support.

## 0. As built — differences from the plan below

| Plan | As built | Why |
| --- | --- | --- |
| Erasure wired into `anonymize_customers` | Wired into `deactivate_users` | The user row is deactivated, not deleted, on every path (account, organization, master); `anonymize_customers` only sees profiles with no account. |
| Link token stored as is | Stored as a SHA-256 hash; only the hash enters the outbox | A database or outbox read cannot link an account. |
| Migrations `p67…`, `q78…`, `r89…` | Same ids and scope | — |
| `_admin_reply` validates the target against `reply_to_message` | Not added | With the composite key `(admin_chat_id, admin_message_id)` a stale row from another chat cannot be selected; Telegram hides the original sender for privacy-protected users, so there is nothing reliable to compare with. |
| Rate-limit bucket for the webhook | Not changed | The existing per-IP limit is unchanged; see Operations. |
| — | Reminders now respect `email_enabled` | They used to ignore the e-mail opt-out. |
| — | `httpx` logger at `WARNING`; log records scrubbed | httpx logs the full URL, including the bot token, at INFO on every call. |
| — | Group chats ignored | The bot is one-to-one; the admin chat is the only exception. |

## 1. Decisions (settled)

| # | Decision |
| --- | --- |
| D1 | Telegram is **additive**. E-mail keeps working exactly as today; Telegram is a second, independent channel. No fallback chain, no "messenger wins". |
| D2 | Support stays a **single platform-wide** `TELEGRAM_ADMIN_CHAT_ID`. No per-tenant routing. |
| D3 | Recipients are **customers *and* org admins/masters**. |
| D4 | **Viber is removed** entirely — code, routes, config, tables, tests, frontend. |

D3 is the decision with the largest blast radius: staff are `users`, not
`customer_profiles`, so the messenger binding and the notification preferences
must be re-keyed from `customer_id` to `user_id`. D4 is sequenced first because
it deletes the tables that re-keying would otherwise have to carry along.

---

## 2. What exists today

| Piece | Where | State |
| --- | --- | --- |
| Support bot (forward + reply) | `services/messaging/telegram.py` | Works. Global admin chat, synchronous, inside the request. |
| Webhook | `api/v1/webhooks.py::telegram_webhook` | Secret-token check, constant-time, fails closed on empty secret. |
| Thread map | `telegram_message_map` | `admin_message_id -> user_chat_id`. See B3. |
| Adapter + wiring | `container.py` (`HttpTelegramApi`, `_NoTelegram`) | Built only when token + admin chat are set. |
| Notification fan-out | `services/notifications/service.py::handle` | Worker-only, via `OutboxRelay`. Channels `internal`, `email` (queued), `viber` (inline). |
| Recipients | `_queue_booking_email` | **Customers only.** Staff receive nothing today. |

### Identity model (confirmed)

- Roles: `admin` (org owner), `staff` (a master), `customer`.
- `users.email` is `NOT NULL` and unique — **every** user already has an e-mail
  address, so staff e-mail needs no new contact field.
- `users.personnel_id` is unique and required for `staff`: the master of a
  booking is at most one user.
- `users.customer_id` is unique and required for `customer`; `organization_id`
  is `NULL` for customers, set for admin/staff.
- An `admin` *may* also carry a `personnel_id`, so a solo owner can be both the
  admin and the booking's master — recipients must be de-duplicated by user id.
- A `customer_profile` can exist with **no** user (a walk-in client created by an
  admin). Such a client can never link Telegram, because linking requires
  authentication. E-mail still reaches them via `customer_profiles.email`.

---

## 3. Blockers to fix before adding the channel

### B1 — `channel` CHECK constraint is too narrow

`database/models/notification.py:31` and migration `h89d1e3f67a9` constrain
`notifications.channel` to `IN ('internal','email')`, while
`NotificationService._send_viber` inserts `channel="viber"`. The insert raises
`IntegrityError`, `EventBus.dispatch` wraps it in `EventDeliveryError`, and the
relay retries — re-sending the Viber message on each of the 8 attempts before
dead-lettering with no e-mail fallback. `test_viber_link_and_notification_fallback`
passes only because the second `run_worker()` lands inside the back-off window.

Removing Viber (Phase 0) removes the live bug; the constraint still has to be
widened to `('internal','email','telegram')` for the new channel.

### B2 — The bot token leaks into the database and the logs

`HttpTelegramApi._base` embeds the token in the URL
(`https://api.telegram.org/bot<TOKEN>`) and `_call` uses
`resp.raise_for_status()`. An `httpx.HTTPStatusError` message contains the full
request URL; that exception reaches `truncate_error`
(`services/shared/retry.py`), which stringifies it verbatim into
`domain_outbox.last_error`, `notifications.last_error`, and the
`outbox.delivery_failed` log line. One 4xx from the Bot API writes the token in
plaintext. `core/privacy.py` scrubs e-mail addresses but has nothing for secrets.

Fix at the adapter: catch `httpx.HTTPError` in `_call` and raise a
`TelegramSendError` whose message never carries the URL; add
`core.privacy.scrub_secrets()` at the `truncate_error` call sites as a second
line of defence.

### B3 — The support routing map is keyed only on `admin_message_id`

`TelegramMessageRow`'s primary key is `admin_message_id` alone — no chat
qualifier, no expiry — and `remember_message` uses `on_conflict_do_nothing`, so
on collision the **old** row wins. Telegram message ids are per-chat and
sequential from 1. When `TELEGRAM_ADMIN_CHAT_ID` changes (a new support group, or
the routine basic-group→supergroup upgrade, which changes the chat id *and*
restarts numbering), fresh forwards collide with stale rows, `user_chat_for`
returns a different customer's chat, and `_admin_reply` sends the answer there.
Nothing logs it: `telegram.reply_without_thread` fires only when the row is
*absent*, not when it is wrong.

Fix: PK `(admin_chat_id, admin_message_id)`, `on_conflict_do_update` so a newer
mapping always wins, and a retention job.

This also bounds a defence-in-depth concern: `_admin_reply` lets the request body
choose both the privilege branch (`chat.id == admin_chat_id`) and the delivery
target (`reply_to_message.message_id`). A never-pruned sequential key space means
that if `TELEGRAM_WEBHOOK_SECRET` leaked, walking `message_id = 1..N` would reach
every customer who ever contacted support. That secret is the sole
authentication on the endpoint and, unlike `secret_key` (`Field(min_length=32)`),
has no minimum length.

### B4 — Linking must not bind whoever merely *presents* the token

`link_viber` sets the binding to the **presenter's** id after consuming the
token. The Telegram deep link delivers its payload as an ordinary `/start
<token>` chat message — exactly the input `_user_message` forwards verbatim into
the shared support chat. Mirroring Viber naively would therefore publish every
customer's one-time token to support staff, and anyone reading it could bind
their *own* Telegram account to that customer and receive their notifications
indefinitely. Neither `customer_profiles.viber_user_id` nor a new binding column
can rely on the database to catch it: `database/models/customer.py:45` has no
uniqueness constraint, so one messenger account can currently be bound to
several customers.

Design rules that follow (§4.4): intercept `/start` *before* any forward, never
log the payload, put a unique constraint on the binding, reject a token
presented by a chat already bound to someone else, and ship unlink in the same
phase as link.

---

## 4. Target design

### 4.1 Recipients

A booking event now fans out to a **set of recipients**, de-duplicated by user id:

| Recipient | Resolution | Channels |
| --- | --- | --- |
| Customer | `booking.customer_id` → `customer_profiles` (e-mail) + the user with that `customer_id` (Telegram) | e-mail + Telegram |
| Master | the user with `personnel_id = booking.personnel_id` | e-mail + Telegram |
| Org admins | users with `organization_id = booking.organization_id AND role = 'admin' AND is_active` | e-mail + Telegram |

Events, unchanged from the current `_EVENT_TEMPLATES` set: `booking.held`,
`booking.confirmed`, `booking.rescheduled`, `booking.cancelled`.
`booking.completed` / `no_show` / `expired` have no template today and stay
silent. The 24 h reminder goes to the customer only.

`booking.held` is the one staff genuinely need pushed: the architecture requires
an admin to confirm within `booking_confirmation_ratio` of the lead time, and
there is no alert for it today.

**Volume.** `booking.held` can now produce up to six messages (3 recipients ×
2 channels). That is what D1 + D3 ask for; the per-user preferences below are the
mitigation, and staff who find the e-mail copy noisy can switch it off without
losing the Telegram push.

**Dedupe keys must include the recipient.** `_dedupe(event, suffix)` is currently
`f"{event.id}:{suffix}"`, which collides as soon as one channel has more than one
recipient. It becomes `f"{event.id}:{channel}:{user_id or 'profile'}"`.

**Staff messages carry no customer contact details** — name, service, date and
time only. Masters' visibility of client contacts is deliberately restricted
(`o56b8c0d24f6_session_cutoff_and_contact_visibility`); a Telegram push must not
route around that.

### 4.2 Identity: the binding is keyed on `user_id`

Every Telegram recipient is an authenticated user, so:

```
telegram_bindings(user_id PK -> users.id CASCADE, chat_id bigint NOT NULL UNIQUE, linked_at)
telegram_link_tokens(token PK, user_id -> users.id CASCADE, expires_at)
notification_preferences(user_id PK -> users.id CASCADE, email_enabled, telegram_enabled, updated_at)
```

`notification_preferences` is re-keyed from `customer_id` to `user_id`; existing
rows map through `users.customer_id`, and rows whose customer has no user are
dropped (they could never have been set — the endpoint requires auth).

`ON DELETE CASCADE` cleans up when a user is deleted, but
`anonymize_customers` does **not** delete the user row
(`users.customer_id` is `ON DELETE SET NULL`), so erasure must delete the
binding explicitly. It currently leaves `viber_user_id` populated — that whole
column goes away in Phase 0, and the new binding is wired into erasure in
Phase 3.

### 4.3 Both channels, independent, queued

```
booking.* ──> OutboxRelay ──> NotificationService.handle
                                  │  (no network calls in the handler)
                                  └─> one `notifications` row per (recipient, channel)
                                        channel='email'    recipient=<address>
                                        channel='telegram' recipient=<chat_id>
                                                  │
                        worker: deliver_pending ──┴─> SMTP | Bot API
                                (retry, back-off, dead-letter, dedupe)
```

Telegram is a **queued** channel from day one — never sent inline from the event
handler, which is how B1 turned into duplicate messages. `dispatch_queued` gains
a `channel` argument (default `"email"`, so existing callers are unchanged),
`deliver_pending` drains both queues, and `_send_queued` dispatches on
`row["channel"]`.

Because the channels are independent (D1), there is no "did Telegram succeed, so
skip e-mail" logic at all: both rows are enqueued up front and each retries on
its own.

**Consent.** `_contact()` currently returns `{"email_enabled": True,
"viber_enabled": True}` whenever `self._messaging is None` or the id does not
parse — it fails open. For Telegram the binding *is* the opt-in: no binding, no
message, regardless of preference defaults. `telegram_enabled` defaults to true
but is only consulted once a binding exists.

### 4.4 Linking: `/start <token>` deep link

1. `POST /notifications/telegram/link` (any authenticated role) →
   `secrets.token_urlsafe(32)` into `telegram_link_tokens`, TTL **15 min**,
   returns `https://t.me/<bot_username>?start=<token>`.
2. The user opens it; Telegram delivers `/start <token>` as message text.
3. The webhook consumes the token — `FOR UPDATE`, delete, *then* check expiry
   (the Viber repository already gets this order right) — and inserts the binding.
4. `DELETE /notifications/telegram/link` unlinks; so do `/stop` and a
   `my_chat_member` update with status `kicked` (the user blocked the bot).

Per B4: command routing runs **before** support forwarding, parsing both
`/start <payload>` and `message.entities` of type `bot_command`; the payload is
never logged; `chat_id` is unique; and a token presented by a chat already bound
to a different user is rejected rather than silently rebound.

### 4.5 Support: store-then-process

The Stripe webhook already does this correctly, and Telegram should match it:

```
POST /webhooks/telegram
  ├─ valid_secret(header)?                                        → 403
  ├─ INSERT telegram_updates(update_id) ON CONFLICT DO NOTHING    (idempotency)
  ├─ outbox event `telegram.update`
  └─ 200 {"ok": true}

worker: TelegramSupportService.handle_update   (forward / reply, with retries)
```

Telegram retries on any non-2xx or timeout, and nothing dedupes `update_id`
today, so a retry re-forwards the message. Moving the Bot API calls into the
worker also stops a slow Telegram from holding a request open and gives support
forwarding the same retry discipline as everything else.

### 4.6 Message text: plain text, no `parse_mode`

Notification text interpolates customer, service and personnel names. The e-mail
path escapes every value (`services/email/service.py::_render`); the messenger
path has none, which is safe **only** while `parse_mode` is unset. Keep it unset,
put the bodies in `services/notifications/text.py`, and assert in a test that no
Bot API payload ever carries `parse_mode`. Service and personnel names are
tenant-controlled and fall back to raw identifiers, so with HTML/MarkdownV2
enabled a name containing `<a href=...>` becomes a phishing primitive in a
message sent by the official bot.

Staff e-mail reuses the existing `EmailTemplate.NOTICE` (`{subject, message}`,
already escaped) rather than four new templates — the same rendered body string
then serves both the notice e-mail and the Telegram message. A dedicated
`staff_booking.html` can come later if richer formatting is wanted.

---

## 5. Phases

### Phase 0 — Remove Viber
Deletes code before anything extends it.
- Delete `services/messaging/viber.py`; drop `ViberService`, `ViberSender`,
  `HttpViberSender`, `Adapters.viber` and the `"viber"` service key from
  `container.py`; drop `get_viber_service` from `api/dependencies.py`.
- Remove `POST /webhooks/viber` and the `valid_signature` import from
  `api/v1/webhooks.py`; remove `POST /notifications/viber/link` and
  `viber_enabled` / `viber_linked` from `api/v1/notifications.py`.
- Strip `_send_viber`, the `viber`/`messaging` constructor args' Viber half, and
  the Viber branch of `_contact` from `services/notifications/service.py`.
- `core/config.py`: drop `viber_auth_token`, `viber_bot_uri`; same in `.env.example`.
- Migration `p67c9d1e35a7_remove_viber`: drop `viber_link_tokens`, drop
  `customer_profiles.viber_user_id`, drop `notification_preferences.viber_enabled`.
  Drop `ViberLinkTokenRow` and the column from the ORM models.
- Tests: delete the four Viber tests in `tests/test_integrations.py`, `FakeViber`
  in `tests/fakes.py`, and `viber=` in the `adapters` fixture.
- Frontend: `viber_enabled` / `viber_linked` / `ViberLink` / `linkViber()` and the
  passthrough in `NotificationsPanel.tsx`.

### Phase 1 — Harden the remaining machinery
- Widen `ck_notifications_channel` to `('internal','email','telegram')` (B1).
- `TelegramSendError` + no URL in error messages; `core.privacy.scrub_secrets()`
  at the `truncate_error` call sites (B2).
- Re-key `telegram_message_map` to `(admin_chat_id, admin_message_id)`,
  `on_conflict_do_update`, and `_admin_reply` validates the resolved target
  against `reply_to_message` before sending (B3).
- `telegram_webhook_secret: str = Field(min_length=32)`.
- `NotificationStore.dispatch_queued(..., channel=...)` + repository change.
- **B1, B2 and B3 are closed here, with no Telegram feature code written.**

### Phase 2 — Identity and schema
Migration `q78d0e2f46b8_telegram_channel`:
- `telegram_bindings(user_id PK, chat_id bigint NOT NULL UNIQUE, linked_at)`
- `telegram_link_tokens(token varchar(80) PK, user_id FK CASCADE, expires_at)`
- `telegram_updates(update_id bigint PK, received_at DEFAULT now())`
- re-key `notification_preferences` to `user_id`, add `telegram_enabled`
- partial index `ix_notifications_telegram_queue` mirroring the e-mail one

Config: `telegram_bot_username` (required to build the deep link).
`SqlUserRepository` gains `admins_for_organization(org_id)`,
`by_personnel_id(personnel_id)` and `by_customer_id(customer_id)` — none exist today.

### Phase 3 — Linking
- New `MessagingService` (`services/messaging/service.py`) owning preferences,
  link tokens and bindings. The preferences endpoints currently hang off
  `get_viber_service`, which Phase 0 deletes.
- `POST` / `DELETE /notifications/telegram/link`; preferences become
  `{email_enabled, telegram_enabled, telegram_linked}` and open to
  `admin`/`staff`/`customer` (today `require_role(CUSTOMER)`); `_customer_id(user)`
  becomes `user.id`.
- Webhook command router: `/start <token>`, `/stop`, `my_chat_member`, **then**
  support forwarding.
- Add the binding to `anonymize_customers` in `database/repositories/erasure.py`.

### Phase 4 — Outbound channel, customers
- `services/notifications/text.py` — per-event plain-text bodies.
- `NotificationService`: `_recipients(event)`, `_eligible_channels(recipient)`,
  recipient-qualified dedupe keys, `_send_queued` dispatching on channel.
- `queue_reminders` uses the same recipient resolution (today it is e-mail-only
  and silently drops customers with no address).
- `container.py`: pass the Telegram sender into `NotificationService`.

### Phase 5 — Staff recipients
- Resolve master + org admins per §4.1, de-duplicated by user id.
- Staff bodies via `queue_notice` / `EmailTemplate.NOTICE`; no contact details.
- `booking.held` is the priority alert (admin must confirm).

### Phase 6 — Support hardening
- Store-then-process webhook, `telegram.update` outbox event, handler in the worker.
- `telegram_message_map` retention job — a new `Job` in `workers/jobs.py` with a
  fresh advisory-lock id (never reuse 1–7).

### Phase 7 — Frontend
- `api/types.ts`: `NotificationPreferences` becomes
  `{email_enabled, telegram_enabled, telegram_linked}`; add `TelegramLink`.
- `api/notifications.ts`: `linkTelegram()`, `unlinkTelegram()`.
- `features/settings/NotificationsPanel.tsx`: a Telegram row — Switch, "Connect
  Telegram" opening the deep link, linked state, disconnect. The panel is reached
  by staff too now, so it must not assume a customer.

### Phase 8 — Docs
`docs/api.md` (endpoints, webhook row, the removed Viber rows),
`docs/backend_architecture.md` (channel table, recipients, the new worker duty),
`docs/database_architecture.md`, `.env.example`.

---

## 6. Tests

| Area | Case |
| --- | --- |
| Viber removal | No route, service key, setting or column remains; the suite passes with the Viber tests deleted. |
| Regression (B1) | A `channel='telegram'` notification row inserts successfully. |
| Regression (B2) | A Bot API 4xx never puts the token into `last_error` or the logs. |
| Regression (B3) | Two admin chats producing the same `message_id` do not cross-route; a newer mapping overwrites an older one. |
| Token leak (B4) | `/start <token>` is **not** forwarded to the admin chat. |
| Binding (B4) | A token presented by a chat already bound to another user is rejected; `chat_id` rejects duplicates. |
| Linking | Happy path; expired token; token replayed twice; link works for `admin`, `staff` and `customer`. |
| Fan-out | One `booking.held` enqueues e-mail **and** Telegram for customer, master and admins; an unlinked recipient gets e-mail only; a recipient who is both admin and master gets one copy. |
| Consent | No binding → no Telegram message whatever the preference says; `email_enabled=false` still sends Telegram, and vice versa. |
| Queue | Telegram send fails → back-off → retry → dead-letter; a delivered message is not re-sent on event redelivery; a failing Telegram send does not affect the e-mail row. |
| Webhook | Bad secret → 403; malformed body → 400; the same `update_id` twice → forwarded once. |
| Formatting | Text containing `<`, `&`, `*`, `_` is delivered intact and no `parse_mode` is sent. |
| Unlink | `/stop`, `my_chat_member: kicked`, and the API endpoint all clear the binding. |
| Erasure | `anonymize_customers` clears the Telegram binding. |
| Staff privacy | A staff message contains no customer phone or e-mail. |

`tests/fakes.py::FakeTelegram` already records `forwarded` and `sent`; it needs a
`fail` flag (as `FakeViber` had) for the retry tests.

---

## 7. Operations

Four settings are needed. **Put the bot token in `.env` directly — do not paste
it into a chat, a ticket or a commit.**

```
TELEGRAM_BOT_TOKEN=        # you have this
TELEGRAM_BOT_USERNAME=     # without the @; needed to build t.me deep links
TELEGRAM_WEBHOOK_SECRET=   # generate: python -c "import secrets; print(secrets.token_urlsafe(32))"
TELEGRAM_ADMIN_CHAT_ID=    # the support group's chat id (negative for groups)
```

- Register the webhook over HTTPS with the secret:
  `setWebhook?url=https://<host>/api/v1/webhooks/telegram&secret_token=<secret>`.
- Enable the bot's privacy mode so it does not receive unrelated group traffic.
- Token rotation: new token → `setWebhook` again → revoke the old one.
- The global 100/min per-IP limit in `core/rate_limit.py` applies to
  `/webhooks/telegram`, and Telegram bursts past it during retries. Give the
  webhook path its own higher bucket.
- After Phase 6 the Bot API is called only from the worker, so the API process
  needs no outbound access to `api.telegram.org`.
- Changing `TELEGRAM_ADMIN_CHAT_ID` is safe only once Phase 1 has re-keyed the
  routing map (B3).
