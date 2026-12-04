# API поиска бизнеса в каталоге

Публичные эндпоинты каталога бизнесов (авторизация не требуется).
Ошибки возвращаются в стандартном формате `{"detail": "<текст на русском>"}`.

---

## 1. Список категорий

### `GET /api/market/categories` → `200`

Возвращает фиксированный список из 12 категорий в порядке отображения.

```json
[
  { "slug": "beauty", "name": "Красота" },
  { "slug": "health", "name": "Медицина и здоровье" },
  { "slug": "sport", "name": "Спорт и фитнес" },
  { "slug": "auto", "name": "Авто" },
  { "slug": "repair", "name": "Ремонт и строительство" },
  { "slug": "education", "name": "Образование" },
  { "slug": "household", "name": "Бытовые услуги" },
  { "slug": "legal-finance", "name": "Юридические и финансовые услуги" },
  { "slug": "photo-video", "name": "Фото и видео" },
  { "slug": "leisure", "name": "Досуг" },
  { "slug": "pets", "name": "Животные" },
  { "slug": "other", "name": "Прочее" }
]
```

---

## 2. Список городов

### `GET /api/market/cities` → `200`

Возвращает фиксированный список из 6 областных центров Беларуси.

```json
[
  { "slug": "minsk", "name": "Минск" },
  { "slug": "gomel", "name": "Гомель" },
  { "slug": "brest", "name": "Брест" },
  { "slug": "vitebsk", "name": "Витебск" },
  { "slug": "grodno", "name": "Гродно" },
  { "slug": "mogilev", "name": "Могилёв" }
]
```

---

## 3. Поиск бизнеса в каталоге

### `GET /api/market/search` → `200`

Возвращает только опубликованные и не заблокированные бизнесы (`status = 'published'` и `blocked_at IS NULL`), отсортированные по дате публикации по убыванию (`published_at DESC`).

### Параметры запроса (query)

| Параметр   | Тип        | По умолчанию | Правила                                                                                                   |
|------------|------------|--------------|-----------------------------------------------------------------------------------------------------------|
| `q`        | string     | `null`       | 0–100 символов. Регистронезависимый поиск по названию бизнеса, названию активных услуг и названию категорий |
| `city`     | string     | `null`       | Слаг города из `GET /api/market/cities`                                                                   |
| `category` | string     | `null`       | Слаг категории из `GET /api/market/categories` (ищет по основной и дополнительным категориям)             |
| `date`     | YYYY-MM-DD | `null`       | Дата в часовом поясе `Europe/Minsk` в пределах `[сегодня, сегодня + 30 дней]`. Оставляет бизнесы со свободным слотом на эту дату (проверяется не более 50 кандидатов) |
| `page`     | int        | `1`          | `1..100000`                                                                                               |
| `limit`    | int        | `20`         | `1..20` (для превью на лендинге передавать `limit=6`)                                                     |

### Пример ответа `200`

```json
{
  "items": [
    {
      "slug": "salon-vesna",
      "name": "Салон красоты «Весна»",
      "description": "Стрижки, окрашивание и уход за волосами",
      "city": { "slug": "minsk", "name": "Минск" },
      "address": "г. Минск, ул. Ленина, 10",
      "categories": [
        { "slug": "beauty", "name": "Красота", "is_primary": true },
        { "slug": "health", "name": "Медицина и здоровье", "is_primary": false }
      ],
      "min_price": "35.00",
      "services_count": 5,
      "nearest_slot": "2026-12-05T07:00:00Z"
    }
  ],
  "total": 42,
  "page": 1,
  "limit": 20,
  "has_more": true,
  "date_filter_applied": true
}
```

### Поля ответа

- `items[].slug` — слаг для перехода на страницу записи `/b/:slug`.
- `items[].city` — объект `{ slug, name }` или `null`.
- `items[].categories` — отсортированы: сначала основная (`is_primary: true`), затем дополнительные по порядку справочника.
- `items[].min_price` — минимальная цена среди активных услуг в BYN (строка с 2 знаками, форматировать как `35 BYN` / `1,5 BYN`) или `null`, если активных услуг нет.
- `items[].services_count` — количество активных услуг бизнеса.
- `items[].nearest_slot` — ближайший свободный слот в UTC ISO (`timestamptz`, отображать в `Europe/Minsk`):
  - при переданном `date` — ближайший слот на эту дату;
  - без `date` — ближайший слот на сегодня;
  - `null`, если Google Календарь не подключён, временно недоступен или слотов нет.
- `total` — общее количество найденных бизнесов.
- `has_more` — есть ли следующая страница (`page * limit < total`) для кнопки «Показать ещё».
- `date_filter_applied` — `false`, если был передан параметр `date`, но Google Календарь временно недоступен (фильтр по дате автоматически отключён, выданы результаты из БД). В этом случае интерфейс должен показать уведомление «Фильтр по дате временно недоступен».

### Ошибки

- `400` `{"detail": "Город не найден"}` — передан неизвестный `city`.
- `400` `{"detail": "Категория не найдена"}` — передана неизвестная `category`.
- `400` `{"detail": "Дата должна быть в пределах 30 дней от сегодня"}` — `date` в прошлом или дальше 30 дней от сегодня (по Минску).
- `422` `{"detail": "Проверьте правильность заполнения полей"}` — `q` длиннее 100 символов, `page < 1`, `limit` вне `1..20` или некорректный формат `date`.

---

## 4. Типы TypeScript для `src/api.ts`

```ts
export type MarketCity = {
  slug: string;
  name: string;
};

export type MarketCategory = {
  slug: string;
  name: string;
};

export type MarketBusinessCategory = MarketCategory & {
  is_primary: boolean;
};

export type MarketBusiness = {
  slug: string;
  name: string;
  description: string;
  city: MarketCity | null;
  address: string | null;
  categories: MarketBusinessCategory[];
  min_price: string | null;
  services_count: number;
  nearest_slot: string | null;
};

export type MarketSearchResponse = {
  items: MarketBusiness[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
  date_filter_applied: boolean;
};
```

---

## Сводка эндпоинтов

| Метод | Путь                     | Назначение                               |
|-------|--------------------------|------------------------------------------|
| GET   | `/api/market/categories` | Справочник 12 категорий каталога         |
| GET   | `/api/market/cities`     | Справочник 6 городов Беларуси            |
| GET   | `/api/market/search`     | Поиск и фильтрация бизнесов в каталоге   |
