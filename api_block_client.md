# API: Блокировка клиента (`block_client`)

Документация по backend API для функции блокировки и разблокировки клиентов организации в OnTime.

## Общее поведение

- Блокировка действует **в пределах одной организации** (`organization_id`): клиент, заблокированный в одной организации, по-прежнему может записываться в другие.
- Заблокированный клиент:
  - **не может** создать новую запись (`POST /api/public/{slug}/bookings` → `403`);
  - **не может** перенести существующую запись (`POST /api/public/bookings/{token}/move` → `403`);
  - **не может** записаться в лист ожидания (`POST /api/public/{slug}/waitlist` → `403`);
  - **не получает** приглашения из листа ожидания и маркетинговые рассылки (Telegram/Email);
  - **может** просмотреть (`GET /api/public/bookings/{token}`) и отменить (`POST /api/public/bookings/{token}/cancel`) уже существующую запись;
  - существующие записи клиента при блокировке **не удаляются** автоматически — владелец при необходимости отклоняет заявки или отменяет записи отдельно.
- Все приватные эндпоинты `/api/clients*` требуют авторизованную сессию владельца организации (cookie). При отсутствии сессии возвращается `401` (`{"detail": "Требуется вход"}`).

---

## Типы для Frontend (`src/api.ts`)

```ts
export type Client = {
  id: number;
  name: string;
  phone: string;
  email: string | null;
  created_at: string; // ISO 8601 (UTC)
  blocked_at: string | null; // ISO 8601 (UTC) или null, если не заблокирован
  block_reason: string | null; // причина блокировки (до 500 символов) или null
  is_blocked: boolean;
};

export type BlockClientIn = {
  reason?: string | null;
};
```

---

## Эндпоинты кабинета владельца

### 1. Список клиентов

`GET /api/clients`

#### Query-параметры

| Параметр | Тип | Обязательный | Описание |
| --- | --- | --- | --- |
| `blocked` | `boolean` | Нет | `true` — только заблокированные, `false` — только активные, не передавать — все клиенты |

#### Ответ `200 OK`

Возвращает массив `Client[]`, отсортированный по дате добавления (сначала новые).

```json
[
  {
    "id": 12,
    "name": "Анна Иванова",
    "phone": "+375291112233",
    "email": "anna@example.by",
    "created_at": "2026-12-01T09:30:00Z",
    "blocked_at": "2026-12-04T14:15:00Z",
    "block_reason": "Не пришёл на запись дважды",
    "is_blocked": true
  }
]
```

#### Пример вызова (`src/api.ts`)

```ts
const allClients = await api<Client[]>("/clients");
const blockedClients = await api<Client[]>("/clients?blocked=true");
```

---

### 2. Заблокировать клиента

`POST /api/clients/{client_id}/block`

Операция идемпотентна: повторный вызов сохраняет исходную дату `blocked_at` и обновляет `block_reason`.

#### Path-параметры

| Параметр | Тип | Описание |
| --- | --- | --- |
| `client_id` | `integer` | ID клиента |

#### Тело запроса (опционально)

```json
{
  "reason": "Не пришёл на запись дважды"
}
```

- Тело запроса можно не передавать (или передать `{}` / `{"reason": null}`).
- Пробелы по краям `reason` обрезаются; строка из одних пробелов сохраняется как `null`.
- Максимальная длина `reason` — **500 символов**.

#### Ответ `200 OK`

Возвращает обновлённый объект `Client`:

```json
{
  "id": 12,
  "name": "Анна Иванова",
  "phone": "+375291112233",
  "email": "anna@example.by",
  "created_at": "2026-12-01T09:30:00Z",
  "blocked_at": "2026-12-04T14:15:00Z",
  "block_reason": "Не пришёл на запись дважды",
  "is_blocked": true
}
```

#### Ошибки

| Статус | `detail` | Причина |
| --- | --- | --- |
| `401` | `Требуется вход` | Пользователь не авторизован |
| `404` | `Клиент не найден` | Клиент не существует или принадлежит другой организации |
| `422` | `Проверьте правильность заполнения полей` | `reason` длиннее 500 символов или неверный тип поля |

#### Пример вызова (`src/api.ts`)

```ts
await api<Client>(`/clients/${client.id}/block`, { reason: reason || null });
// или без причины:
await api<Client>(`/clients/${client.id}/block`, {});
```

---

### 3. Разблокировать клиента

`POST /api/clients/{client_id}/unblock`

Операция идемпотентна: сбрасывает `blocked_at` и `block_reason` в `null` (`is_blocked: false`).

#### Path-параметры

| Параметр | Тип | Описание |
| --- | --- | --- |
| `client_id` | `integer` | ID клиента |

#### Тело запроса

Не требуется.

#### Ответ `200 OK`

Возвращает обновлённый объект `Client`:

```json
{
  "id": 12,
  "name": "Анна Иванова",
  "phone": "+375291112233",
  "email": "anna@example.by",
  "created_at": "2026-12-01T09:30:00Z",
  "blocked_at": null,
  "block_reason": null,
  "is_blocked": false
}
```

#### Ошибки

| Статус | `detail` | Причина |
| --- | --- | --- |
| `401` | `Требуется вход` | Пользователь не авторизован |
| `404` | `Клиент не найден` | Клиент не существует или принадлежит другой организации |

#### Пример вызова (`src/api.ts`)

```ts
await api<Client>(`/clients/${client.id}/unblock`, undefined, "POST");
```

---

## Изменения в публичных эндпоинтах

Для заблокированного клиента следующие публичные запросы возвращают **`403 Forbidden`**:

- `POST /api/public/{slug}/bookings`
- `POST /api/public/bookings/{token}/move`
- `POST /api/public/{slug}/waitlist`

Тело ответа:

```json
{
  "detail": "Запись недоступна. Свяжитесь с организацией"
}
```

> В `BookingPage.tsx`, `WaitlistForm.tsx` и `CancelPage.tsx` функция `api(...)` автоматически пробрасывает `error.detail` в `ApiError.message`, поэтому сообщение отобразится пользователю в блоке ошибки без дополнительной обработки.

---

## Рекомендации по интеграции в Frontend

1. В `src/api.ts` расширить тип `Client` полями `blocked_at`, `block_reason`, `is_blocked`.
2. На странице `src/pages/app/Clients.tsx`:
   - добавить фильтр «Все / Активные / Заблокированные» (`?blocked=true` / `?blocked=false`);
   - отображать статус блокировки (и `block_reason` при наличии) в строке клиента;
   - добавить действие «Заблокировать» (с опциональным полем причины, `maxLength={500}`) и «Разблокировать» с инвалидацией `queryKey: ["/clients"]` через `queryClient.invalidateQueries`.
