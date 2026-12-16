# API: Карточка бизнеса (`/b/:slug`)

Документация для фронтенда по задаче **«Добавить возможность открыть карточку бизнеса»** (ТЗ §4.2.5.4, D32, D33, D66).

Базовый префикс всех эндпоинтов: `/api`. Авторизация для публичных эндпоинтов `/api/public/*` не требуется. Все тексты ошибок (`detail`) возвращаются на русском языке.

---

## 1. Открыть карточку бизнеса

### `GET /api/public/{slug}`

Возвращает полные данные публичной карточки бизнеса и мастера записи на одной странице `/b/:slug`.
Обратная совместимость с текущим `BookingPage.tsx` сохранена: поля `name`, `slug`, `services`, `ai_voice` остались на прежних местах.

#### Параметры пути
| Параметр | Тип | Описание |
|---|---|---|
| `slug` | `string` | Уникальный адрес страницы бизнеса (`^[a-z0-9-]{3,40}$`) |

#### Успешный ответ — `200 OK`
```json
{
  "name": "Салон «Красота»",
  "slug": "salon-krasota",
  "description": "Современная студия красоты в центре Минска с опытными мастерами.",
  "address": "г. Минск, пр. Независимости, 10",
  "phone": "+375291112233",
  "city": {
    "id": 1,
    "name": "Минск",
    "slug": "minsk"
  },
  "categories": [
    {
      "id": 1,
      "name": "Красота",
      "slug": "beauty",
      "is_primary": true
    },
    {
      "id": 2,
      "name": "Медицина и здоровье",
      "slug": "health",
      "is_primary": false
    }
  ],
  "photos": [
    {
      "id": 10,
      "url": "/api/public/salon-krasota/photos/10",
      "position": 0,
      "width": 1600,
      "height": 1200
    },
    {
      "id": 11,
      "url": "/api/public/salon-krasota/photos/11",
      "position": 1,
      "width": 1200,
      "height": 900
    }
  ],
  "services": [
    {
      "id": 5,
      "title": "Стрижка",
      "duration_min": 60,
      "price": "45.00",
      "is_active": true
    }
  ],
  "staff": [
    {
      "id": 3,
      "name": "Оксана",
      "service_ids": [5]
    }
  ],
  "rating": 4.7,
  "reviews_count": 12,
  "ai_voice": true
}
```

#### Правила отображения на фронтенде
- **`photos`**: до 10 элементов, отсортированы по `position` по возрастанию. Первый элемент (`photos[0]`) — **обложка** карточки.
- **`categories`**: отсортированы так, что основная категория (`is_primary: true`) всегда идёт первой, затем дополнительные по `position`.
- **`services`**: только активные услуги (`is_active: true`). Цена в BYN приходит строкой с двумя знаками (`"45.00"`), форматировать как `45 BYN` / `1,5 BYN` (`ru-RU`).
- **`staff`**: только активные мастера, у которых есть хотя бы одна активная услуга; `service_ids` содержит только ID активных услуг из `services`.
- **`rating` и `reviews_count`** (D32):
  - Если `rating !== null` (`reviews_count >= 3`) — показывать средний рейтинг с одним знаком после запятой (например, `4,7`).
  - Если `rating === null` (`reviews_count < 3`) — вместо числового рейтинга показывать бейдж **«Новый»**.
- **`city`**, **`address`**, **`phone`**: могут быть `null`, если бизнес ещё не заполнил эти поля.
- **`description`**: строка `0–2000` символов (может быть пустой `""`).

#### Ошибки
- `404 Not Found`: `{"detail": "Организация не найдена"}`

---

## 2. Отзывы бизнеса (постранично)

### `GET /api/public/{slug}/reviews`

Возвращает опубликованные отзывы о бизнесе, отсортированные от новых к старым (`published_at DESC, id DESC`).

#### Query-параметры
| Параметр | Тип | По умолчанию | Ограничения |
|---|---|---|---|
| `page` | `integer` | `1` | `>= 1` |
| `limit` | `integer` | `10` | `1..50` (по ТЗ D32 — 10 отзывов на страницу) |

#### Успешный ответ — `200 OK`
```json
{
  "items": [
    {
      "id": 42,
      "rating": 5,
      "text": "Отличный мастер, всё аккуратно и вовремя!",
      "author_name": "Анна",
      "created_at": "2030-01-10T11:30:00Z",
      "published_at": "2030-01-10T14:00:00Z",
      "reply": {
        "text": "Спасибо за отзыв, ждём вас снова!",
        "created_at": "2030-01-10T15:10:00Z"
      }
    },
    {
      "id": 41,
      "rating": 4,
      "text": "Хорошо, но немного ждала.",
      "author_name": "Клиент",
      "created_at": "2030-01-09T10:00:00Z",
      "published_at": "2030-01-09T12:00:00Z",
      "reply": null
    }
  ],
  "total": 12,
  "page": 1,
  "limit": 10,
  "pages": 2
}
```

- Если клиент удалил профиль, `author_name` автоматически возвращается как `"Клиент"`.
- `reply` равен `null`, если владелец ещё не ответил на отзыв.

#### Ошибки
- `404 Not Found`: `{"detail": "Организация не найдена"}`
- `422 Unprocessable Entity`: `{"detail": "Проверьте правильность заполнения полей"}`

---

## 3. Фотография бизнеса

### `GET /api/public/{slug}/photos/{photo_id}`

Отдаёт бинарный файл фотографии (JPG / PNG / WebP) с заголовком `Cache-Control: public, max-age=86400`.
URL каждой фотографии приходит готовым в массиве `photos[].url` ответа `GET /api/public/{slug}` — использовать напрямую в `<img src={photo.url} />`.

#### Ошибки
- `404 Not Found`: `{"detail": "Организация не найдена"}` или `{"detail": "Фото не найдено"}`

---

## 4. Свободные слоты и запись (существующие эндпоинты)

Работают на той же странице `/b/:slug` при нажатии «Записаться»:

- `GET /api/public/{slug}/staff?service_id={id}` — мастера выбранной услуги.
- `GET /api/public/{slug}/slots?service_id={id}&day=YYYY-MM-DD[&staff_id={id}]` — свободные слоты.
  - Чтение слотов кэшируется на бэкенде на **60 секунд** (D66).
  - При создании/переносе/отмене записи кэш для затронутого мастера и дня сбрасывается.
- `POST /api/public/{slug}/bookings` — создание записи.
  - Всегда перепроверяет слот в Google Calendar **без кэша**. Если слот уже заняли, возвращает `409 Conflict` (`{"detail": "Это время уже заняли, выберите другое"}`).

---

## 5. Кабинет владельца (обновление полей карточки)

### `GET /api/org` и `PATCH /api/org`

В `OrgOut` добавлено поле `description: string` (плюс уже существующие `address`, `phone`).
В `PATCH /api/org` теперь можно передавать опциональные поля:
- `description`: `string` (до 2000 символов)
- `address`: `string` (`1..200` символов, не пустая строка)
- `phone`: `string` (`^\+375[0-9]{9}$`)

---

## 6. TypeScript-типы для `ontime-frontend/src/api.ts`

```ts
export type City = {
  id: number;
  name: string;
  slug: string;
};

export type PublicCategory = {
  id: number;
  name: string;
  slug: string;
  is_primary: boolean;
};

export type BusinessPhoto = {
  id: number;
  url: string;
  position: number;
  width: number;
  height: number;
};

export type PublicCardStaff = {
  id: number;
  name: string;
  service_ids: number[];
};

export type PublicOrg = Pick<Org, "name" | "slug"> & {
  description: string;
  address: string | null;
  phone: string | null;
  city: City | null;
  categories: PublicCategory[];
  photos: BusinessPhoto[];
  services: Service[];
  staff: PublicCardStaff[];
  rating: number | null;
  reviews_count: number;
  ai_voice: boolean;
};

export type ReviewReply = {
  text: string;
  created_at: string;
};

export type PublicReview = {
  id: number;
  rating: number;
  text: string;
  author_name: string;
  created_at: string;
  published_at: string | null;
  reply: ReviewReply | null;
};

export type ReviewsPage = {
  items: PublicReview[];
  total: number;
  page: number;
  limit: number;
  pages: number;
};
```
