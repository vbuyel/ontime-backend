# API: Поиск бизнеса в каталоге (`catalog_business_search`)

Публичное API каталога бизнесов (Линия B / Маркетплейс). Авторизация не требуется.

Базовый префикс: `/api/market`.

---

## 1. Список категорий

`GET /api/market/categories`

Возвращает фиксированный список из 12 категорий в порядке отображения (`position`).

### Ответ `200 OK`

```json
[
  { "slug": "beauty", "name": "Красота", "position": 1 },
  { "slug": "health", "name": "Медицина и здоровье", "position": 2 },
  { "slug": "sport", "name": "Спорт и фитнес", "position": 3 },
  { "slug": "auto", "name": "Авто", "position": 4 },
  { "slug": "repair", "name": "Ремонт и строительство", "position": 5 },
  { "slug": "education", "name": "Образование", "position": 6 },
  { "slug": "household", "name": "Бытовые услуги", "position": 7 },
  { "slug": "legal-finance", "name": "Юридические и финансовые услуги", "position": 8 },
  { "slug": "photo-video", "name": "Фото и видео", "position": 9 },
  { "slug": "leisure", "name": "Досуг", "position": 10 },
  { "slug": "pets", "name": "Животные", "position": 11 },
  { "slug": "other", "name": "Прочее", "position": 12 }
]
```

---

## 2. Список городов

`GET /api/market/cities`

Возвращает фиксированный список из 6 областных центров Беларуси.

### Ответ `200 OK`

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

## 3. Поиск бизнесов в каталоге

`GET /api/market/search`

Возвращает только опубликованные (`status = "published"`) и не заблокированные (`blocked_at IS NULL`) бизнесы.

### Query-параметры

| Параметр | Тип | По умолчанию | Правила валидации и поведение |
|---|---|---|---|
| `q` | `string` | `null` | 0–100 символов. Регистронезависимый поиск подстроки по названию бизнеса, названию активных услуг и названию категорий бизнеса |
| `city` | `string` | `null` | Слаг города из `GET /api/market/cities` |
| `category` | `string` | `null` | Слаг категории из `GET /api/market/categories` |
| `date` | `YYYY-MM-DD` | `null` | Дата в пределах 30 календарных дней от текущего дня (`Europe/Minsk`). Возвращает только бизнесы со свободным слотом на эту дату (проверяется до 50 кандидатов через 60-секундный кэш занятости) |
| `page` | `integer` | `1` | `1..10000` |
| `limit` | `integer` | `20` | `1..20` (для превью на лендинге запрашивать `limit=6`) |

### Сортировка по умолчанию

По `published_at DESC` (nulls last), при равенстве — по `id DESC`.

### Ответ `200 OK`

```json
{
  "items": [
    {
      "id": 42,
      "name": "Салон Шарм",
      "slug": "salon-sharm",
      "description": "Стрижки, окрашивание и уход в центре Минска.",
      "address": "г. Минск, пр-т Независимости, 25",
      "city": { "slug": "minsk", "name": "Минск" },
      "categories": [
        { "slug": "beauty", "name": "Красота", "is_primary": true }
      ],
      "min_price": "35.00",
      "rating": null,
      "reviews_count": 0,
      "cover_url": null,
      "nearest_slot": "2026-12-05T10:00:00+03:00",
      "is_promoted": false,
      "published_at": "2026-12-01T12:00:00Z"
    }
  ],
  "total": 1,
  "page": 1,
  "limit": 20,
  "has_more": false,
  "date_filter_applied": true
}
```

### Поля ответа

| Поле | Тип | Описание |
|---|---|---|
| `items` | `MarketBusiness[]` | Карточки бизнесов текущей страницы |
| `total` | `number` | Общее количество найденных бизнесов |
| `page` | `number` | Текущая страница |
| `limit` | `number` | Размер страницы |
| `has_more` | `boolean` | Есть ли следующая страница (для кнопки «Показать ещё») |
| `date_filter_applied` | `boolean` | `true`, если передан `date` и фильтр успешно применён. Если `date` передан, но Google Calendar недоступен, бэкенд отключает фильтр по дате и возвращает `date_filter_applied: false` (интерфейс должен показать «Фильтр по дате временно недоступен») |

### Поля карточки (`MarketBusiness`)

- `min_price`: минимальная цена активных услуг бизнеса в BYN (строка Decimal, например `"45.00"`), либо `null`, если активных услуг нет.
- `nearest_slot`: ближайшее свободное время (`ISO 8601`) на выбранную `date` (или на сегодня, если `date` не задан), либо `null`.
- `rating` / `reviews_count`: средний рейтинг (показывается при `reviews_count >= 3`; при `0..2` показывать бейдж «Новый»).
- `cover_url`: URL обложки бизнеса (или `null`, пока фото не загружены).
- `is_promoted`: признак выделенного размещения (показывать пометку «Реклама»).

---

## 4. Ошибки

Все ошибки возвращаются в стандартном формате `{ "detail": "<сообщение на русском>" }`:

| HTTP | Когда возникает | Пример `detail` |
|---|---|---|
| `400` | Неизвестный `city` | `"Указанный город не найден"` |
| `400` | Неизвестный `category` | `"Указанная категория не найдена"` |
| `400` | `date` в прошлом или дальше 30 дней от сегодня | `"Дата должна быть в пределах 30 дней от сегодня"` |
| `422` | Нарушены ограничения типов/диапазонов (`q > 100`, `page < 1`, `limit < 1` или `> 20`, неверный формат `date`) | `"Проверьте правильность заполнения полей"` |

---

## 5. TypeScript-типы для `ontime-frontend/src/api.ts`

```ts
export type MarketCity = {
  slug: string;
  name: string;
};

export type MarketCategory = {
  slug: string;
  name: string;
  position: number;
};

export type MarketBusinessCategory = {
  slug: string;
  name: string;
  is_primary: boolean;
};

export type MarketBusiness = {
  id: number;
  name: string;
  slug: string;
  description: string;
  address: string | null;
  city: MarketCity | null;
  categories: MarketBusinessCategory[];
  min_price: string | null;
  rating: number | null;
  reviews_count: number;
  cover_url: string | null;
  nearest_slot: string | null;
  is_promoted: boolean;
  published_at: string | null;
};

export type MarketSearchResponse = {
  items: MarketBusiness[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
  date_filter_applied: boolean;
};

export type MarketSearchParams = {
  q?: string;
  city?: string;
  category?: string;
  date?: string; // YYYY-MM-DD
  page?: number;
  limit?: number;
};
```

### Пример вызова

```ts
const params = new URLSearchParams();
if (q) params.set("q", q);
if (city) params.set("city", city);
if (category) params.set("category", category);
if (date) params.set("date", date);
params.set("page", String(page));
params.set("limit", String(limit));

const data = await api<MarketSearchResponse>(`/market/search?${params.toString()}`);
```

### Рекомендации по интеграции на frontend

1. Ссылка из карточки выдачи на страницу записи должна передавать `?src=catalog`: `/b/${item.slug}?src=catalog`.
2. Если пользователь выбрал `date`, а в ответе `data.date_filter_applied === false`, показать уведомление «Фильтр по дате временно недоступен» и отобразить полученные `data.items`.
3. Для дозагрузки страниц использовать кнопку «Показать ещё», пока `data.has_more === true`.
4. Для блока превью на лендинге запрашивать `GET /api/market/search?limit=6`.
