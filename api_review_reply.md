# API: Ответ владельца на отзыв (`review_reply`)

Документация для интеграции на стороне `ontime-frontend` (раздел кабинета владельца `/app/reviews`).

- **Базовый префикс:** `/api` (в `ontime-frontend/src/api.ts` хелпер `api()` добавляет `/api` автоматически).
- **Аутентификация:** cookie-сессия `ot_session` (только владелец бизнеса, аналогично `/api/callbacks`, `/api/records`).
- **Формат времени:** ISO 8601 с часовым поясом (UTC в ответе; на UI отображать в `Europe/Minsk` через `src/format.ts`).
- **Формат ошибок:** `{ "detail": "<сообщение на русском>" }` (обрабатывается `ApiError` в `src/api.ts`).

---

## 1. Список отзывов организации

```http
GET /api/reviews
```

Возвращает все отзывы текущей организации (все статусы: `pending`, `published`, `rejected`, `blocked`), отсортированные от новых к старым (`created_at DESC, id DESC`).

### Ответ `200 OK`

```json
[
  {
    "id": 12,
    "rating": 5,
    "text": "Отличный мастер, всё аккуратно и вовремя!",
    "status": "published",
    "author_name": "Анна",
    "created_at": "2026-12-04T12:30:00Z",
    "published_at": "2026-12-04T13:00:00Z",
    "reply": {
      "review_id": 12,
      "text": "Спасибо за тёплый отзыв! Будем рады видеть вас снова.",
      "created_at": "2026-12-04T14:15:00Z"
    }
  },
  {
    "id": 11,
    "rating": 4,
    "text": "Хороший салон, но немного пришлось подождать.",
    "status": "pending",
    "author_name": "Клиент",
    "created_at": "2026-12-03T18:10:00Z",
    "published_at": null,
    "reply": null
  }
]
```

### Поля `ReviewOut`

| Поле | Тип | Описание |
|---|---|---|
| `id` | `number` | Идентификатор отзыва |
| `rating` | `number` | Оценка от `1` до `5` |
| `text` | `string` | Текст отзыва (1–1000 символов) |
| `status` | `"pending" \| "published" \| "rejected" \| "blocked"` | Статус модерации отзыва |
| `author_name` | `string` | Имя клиента; если данные автора удалены (`client_id = null`), возвращается `"Клиент"` |
| `created_at` | `string` (ISO 8601) | Дата и время создания отзыва |
| `published_at` | `string \| null` | Дата и время публикации (для неопубликованных — `null`) |
| `reply` | `ReviewReply \| null` | Ответ владельца, если уже опубликован, иначе `null` |

### Коды ошибок

| HTTP | `detail` | Причина |
|---|---|---|
| `401` | `"Требуется вход"` | Пользователь не авторизован |

---

## 2. Ответить на отзыв

```http
POST /api/reviews/{review_id}/reply
Content-Type: application/json
```

Публикует ответ владельца на отзыв **сразу, без модерации**. На один отзыв можно оставить **только один** ответ. Ответить можно только на отзыв в статусе `published`.

### Параметры пути

| Параметр | Тип | Описание |
|---|---|---|
| `review_id` | `number` | Идентификатор отзыва |

### Тело запроса (`ReviewReplyIn`)

```json
{
  "text": "Спасибо за отзыв! Ждём вас снова."
}
```

| Поле | Тип | Ограничения |
|---|---|---|
| `text` | `string` | Обязательно. Пробелы по краям обрезаются (`trim`), длина после обрезки: **от 1 до 1000 символов**. |

### Ответ `201 Created` (`ReviewReplyOut`)

```json
{
  "review_id": 12,
  "text": "Спасибо за отзыв! Ждём вас снова.",
  "created_at": "2026-12-04T14:15:00Z"
}
```

| Поле | Тип | Описание |
|---|---|---|
| `review_id` | `number` | Идентификатор отзыва |
| `text` | `string` | Опубликованный текст ответа (после `trim`) |
| `created_at` | `string` (ISO 8601) | Дата и время публикации ответа |

### Коды ошибок

| HTTP | `detail` | Причина |
|---|---|---|
| `401` | `"Требуется вход"` | Пользователь не авторизован |
| `404` | `"Отзыв не найден"` | Отзыв не существует или принадлежит другой организации |
| `409` | `"Ответить можно только на опубликованный отзыв"` | Статус отзыва `pending`, `rejected` или `blocked` |
| `409` | `"Ответ на этот отзыв уже опубликован"` | На этот отзыв уже есть ответ владельца |
| `422` | `"Проверьте правильность заполнения полей"` | Пустой текст, только пробелы или длина > 1000 символов |

---

## 3. Примеры для `ontime-frontend`

### Типы для `src/api.ts`

```ts
export type ReviewStatus = "pending" | "published" | "rejected" | "blocked";

export type ReviewReply = {
  review_id: number;
  text: string;
  created_at: string;
};

export type Review = {
  id: number;
  rating: number;
  text: string;
  status: ReviewStatus;
  author_name: string;
  created_at: string;
  published_at: string | null;
  reply: ReviewReply | null;
};
```

### Вызовы через `api()` и `@tanstack/react-query`

```ts
// Загрузка списка отзывов
const reviews = useQuery({
  queryKey: ["reviews"],
  queryFn: () => api<Review[]>("/reviews"),
});

// Отправка ответа владельца
const sendReply = useMutation({
  mutationFn: ({ reviewId, text }: { reviewId: number; text: string }) =>
    api<ReviewReply>(`/reviews/${reviewId}/reply`, { text }),
  onSuccess: () => queryClient.invalidateQueries({ queryKey: ["reviews"] }),
});
```

### Рекомендации для UI

- Показывать форму/кнопку «Ответить» только если `review.status === "published" && review.reply === null`.
- Валидировать на клиенте длину `text.trim()`: `1..1000` символов, показывать счётчик символов (например, `0 / 1000`).
- После `201 Created` сразу отображать блок ответа под отзывом (или инвалидировать `["reviews"]`) и скрывать форму ответа.
- Ошибки (`ApiError.message`) показывать напрямую пользователю — тексты уже локализованы на русском.
