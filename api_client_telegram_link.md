# Привязка Telegram для клиента

Backend-часть готова на ветке `feature/client-telegram-link`. Ошибки возвращаются в формате `{"detail": "<русский текст>"}`, поэтому существующий helper `api()` из `src/api.ts` преобразует их в `ApiError(status, detail)`.

Если у организации подключён собственный Telegram-бот (`telegram_bot` в «Подключениях»), ссылки ведут на него (при переподключении сохраняется `username` из `getMe`); иначе используется общий бот OnTime (`SHARED_BOT_USERNAME`).

---

## 1. Кабинет владельца (требуется cookie сессии `ot_session`)

### `GET /api/clients/{client_id}/telegram`

Возвращает текущий статус привязки Telegram клиента и персональную deep-ссылку для привязки. Удобно использовать в карточке клиента и для polling/обновления статуса после перехода клиента в бот.

**200**

```json
{
  "client_id": 12,
  "telegram_linked": false,
  "url": "https://t.me/ontime_bot?start=c_..."
}
```

| Поле              | Тип            | Описание                                                                              |
|-------------------|----------------|---------------------------------------------------------------------------------------|
| `client_id`       | `number`       | ID клиента                                                                            |
| `telegram_linked` | `boolean`      | `true`, если у клиента уже привязан `telegram_chat_id`                                |
| `url`             | `string \| null` | Deep-ссылка на бота для привязки клиента (`null`, если бот не настроен)             |

| Статус | `detail`           | Когда                                              |
|--------|--------------------|----------------------------------------------------|
| 401    | «Требуется вход»   | Нет валидной сессии                                |
| 404    | «Клиент не найден» | Клиент не существует или принадлежит другой орг-ии |

---

### `DELETE /api/clients/{client_id}/telegram`

Отвязывает Telegram от клиента (`telegram_chat_id = null`). Операция идемпотентна.

**204 No Content** (тело ответа пустое)

| Статус | `detail`           | Когда                                              |
|--------|--------------------|----------------------------------------------------|
| 401    | «Требуется вход»   | Нет валидной сессии                                |
| 404    | «Клиент не найден» | Клиент не существует или принадлежит другой орг-ии |

---

### `GET /api/telegram/link`

Единый эндпоинт получения deep-ссылки привязки клиента (ТЗ 4.2.10.3 / 4.2.19). Поддерживает два режима:

1. **Из кабинета владельца** (с cookie сессии): `GET /api/telegram/link?client_id=12`
2. **Публично по токену записи** (без сессии, например со страницы `/c/:token` или `/b/:slug/done/:token`): `GET /api/telegram/link?token=<booking_token>`

**200**

```json
{
  "url": "https://t.me/ontime_bot?start=c_...",
  "telegram_linked": false
}
```

| Поле              | Тип       | Описание                                               |
|-------------------|-----------|--------------------------------------------------------|
| `url`             | `string`  | Подписанная deep-ссылка `https://t.me/<bot>?start=c_…` |
| `telegram_linked` | `boolean` | `true`, если Telegram уже привязан у этого клиента     |

| Статус | `detail`                            | Когда                                                       |
|--------|-------------------------------------|-------------------------------------------------------------|
| 400    | «Укажите клиента или токен записи»  | Вызов без `token` и без `client_id` (при наличии сессии)    |
| 400    | «Telegram-бот не настроен»          | Нет ни собственного бота с `username`, ни `SHARED_BOT_USERNAME` |
| 401    | «Требуется вход»                    | Вызов без `token` и без валидной сессии                     |
| 404    | «Клиент не найден»                  | `client_id` не найден или принадлежит другой организации    |
| 404    | «Ссылка недействительна» / «Запись отменена» | Невалидный или удалённый `token` записи             |

---

## 2. Публичные эндпоинты (обратно совместимые дополнения)

### `GET /api/public/bookings/{token}` и `POST /api/public/bookings/{token}/move`

Добавлено поле `telegram_linked: boolean`:

```json
{
  "slug": "salon",
  "service": "Стрижка",
  "service_id": 1,
  "staff": "Оксана",
  "staff_id": 2,
  "starts_at": "2030-01-15T09:00:00Z",
  "telegram_link": "https://t.me/ontime_bot?start=c_...",
  "telegram_linked": false,
  "confirm_by": "2030-01-14T20:00:00Z"
}
```

- Если `telegram_linked === false` и `telegram_link !== null` — показывать кнопку «Получать уведомления в Telegram» (открывает `telegram_link`).
- Если `telegram_linked === true` (`telegram_link === null`) — показывать статус «Telegram подключён».
- Если `telegram_linked === false` и `telegram_link === null` — бот не настроен, кнопку не показывать.

### `POST /api/public/{slug}/waitlist`

Добавлено поле `telegram_linked: boolean`:

```json
{
  "telegram_link": "https://t.me/ontime_bot?start=c_...",
  "telegram_linked": false
}
```

### `GET /api/public/{slug}`

Добавлено поле `telegram_bot_url: string | null`:

```json
{
  "name": "Салон",
  "slug": "salon",
  "services": [],
  "ai_voice": true,
  "telegram_bot_url": "https://t.me/ontime_bot"
}
```

Позволяет показать на витрине `/b/:slug` ссылку на бота, где клиент может нажать `Start` и поделиться подтверждённым номером телефона (`Поделиться номером`) для привязки без токена записи.

---

## TypeScript-типы для `src/api.ts`

```ts
export type ClientTelegram = {
  client_id: number;
  telegram_linked: boolean;
  url: string | null;
};

export type ClientTelegramLink = {
  url: string;
  telegram_linked: boolean;
};

// Расширение существующих типов:
// PublicOrg: добавить `telegram_bot_url: string | null`
// PublicBooking: добавить `telegram_linked: boolean`

// Примеры вызовов:
const status = await api<ClientTelegram>(`/clients/${clientId}/telegram`);
const link = await api<ClientTelegramLink>(`/telegram/link?client_id=${clientId}`);
const byToken = await api<ClientTelegramLink>(`/telegram/link?token=${encodeURIComponent(token)}`);
await api(`/clients/${clientId}/telegram`, undefined, "DELETE");
```

---

## Что нужно сделать на frontend

1. **Карточка / список клиентов (`/app/clients`)**:
   - Показывать статус Telegram («Подключён» / «Не подключён») из `GET /api/clients/{client_id}/telegram`.
   - Кнопка «Скопировать ссылку для Telegram» (копирует `url` из `GET /api/clients/{client_id}/telegram` или `GET /api/telegram/link?client_id=...`).
   - Кнопка «Отвязать Telegram» (вызывает `DELETE /api/clients/{client_id}/telegram`, после чего инвалидирует query).
2. **Публичные страницы (`/b/:slug/done/:token`, `/c/:token`, лист ожидания)**:
   - Использовать `telegram_linked`, чтобы отличать «Telegram уже подключён» от «бот не настроен».
   - При желании добавить на `/b/:slug` ссылку «Открыть Telegram-бот» на `telegram_bot_url`.
